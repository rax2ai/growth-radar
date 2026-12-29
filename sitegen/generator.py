"""每日机会雷达静态站生成器（V0.5，对标「风口雷达」形态）。

- 数据：daily_issues / daily_opportunities（多源采集 + LLM 分析）
- 视觉：中文玻璃拟态 + 渐变封面卡片 + 期号/分类/专题/复盘账本
- 全部 URL 为目录式，支持子路径部署（GitHub Pages 项目站 /growth-radar/）
- 模板 Jinja2 autoescape 全开，AI 生成内容同样转义
"""
from __future__ import annotations

import hashlib
import json
import logging
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from jinja2 import Environment, FileSystemLoader, select_autoescape

from daily import store as daily_store
from daily.constants import CATEGORIES, CATEGORY_BY_KEY
from sitegen.text import render_rich_text
from storage.repository import Repository

log = logging.getLogger("goi.site")

TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"

VERDICT_LABEL = {"build_adjacent": "值得做周边", "watch": "继续观察", "skip": "看看就好"}

FAVICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
<rect width="64" height="64" rx="8" fill="#1d1a16"/>
<rect x="14" y="14" width="36" height="4" fill="#f6f1e8"/>
<rect x="14" y="30" width="24" height="4" fill="#f6f1e8"/>
<rect x="14" y="46" width="12" height="4" fill="#c04a2b"/>
</svg>
"""


def sparkline_svg(points: list[int], width: int = 240, height: int = 48) -> str:
    """把 star 序列画成内联 SVG 折线（GitHub 项目页用）。"""
    if len(points) < 2:
        return ""
    lo, hi = min(points), max(points)
    span = max(hi - lo, 1)
    step = width / (len(points) - 1)
    coords = " ".join(
        f"{i * step:.1f},{height - (p - lo) / span * (height - 4) - 2:.1f}"
        for i, p in enumerate(points)
    )
    return (f'<svg class="spark" width="{width}" height="{height}" '
            f'viewBox="0 0 {width} {height}" xmlns="http://www.w3.org/2000/svg">'
            f'<polyline points="{coords}" fill="none" stroke="#2563eb" stroke-width="2"/>'
            f"</svg>")


class SiteGenerator:
    def __init__(self, repo: Repository, config: dict):
        self.repo = repo
        self.cfg = config.get("site", {})
        self.base_url = self.cfg.get("base_url", "").rstrip("/")
        self.base_path = urlparse(self.base_url).path.rstrip("/")
        self.now = datetime.now(timezone.utc)
        self.env = Environment(
            loader=FileSystemLoader(str(TEMPLATE_DIR)),
            autoescape=select_autoescape(("html", "xml")),
        )
        self.env.filters["rich_text"] = render_rich_text
        # CSS 内容哈希做缓存击穿，避免托管平台边缘缓存导致旧样式
        css_hash = hashlib.sha256((TEMPLATE_DIR / "style.css").read_bytes()).hexdigest()[:8]
        self.env.globals.update(
            asset_version=css_hash,
            site_name=self.cfg.get("name", "机会信号"),
            tagline=self.cfg.get("tagline", ""),
            description=self.cfg.get("description", ""),
            base_url=self.base_url,
            base_path=self.base_path,
            ga_measurement_id=(self.cfg.get("analytics") or {}).get("ga_measurement_id", ""),
            generated_at=self.now.strftime("%Y-%m-%d %H:%M UTC"),
            categories=CATEGORIES,
            verdict_label=VERDICT_LABEL,
        )
        self.written: list[Path] = []

    def _render(self, template: str, out: Path, **ctx):
        html = self.env.get_template(template).render(**ctx)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(html, encoding="utf-8")
        self.written.append(out)

    def _url(self, path: Path, dist: Path) -> str:
        r = path.relative_to(dist)
        if r.name == "index.html":
            r = r.parent
        s = "" if str(r) in (".", "") else str(r).replace("\\", "/").strip("/")
        return f"{self.base_url}/{s}/" if s else f"{self.base_url}/"

    def _load_projects(self, conn) -> list[dict]:
        """已分析的 GitHub 项目（每个仓库取最新一条分析）。"""
        rows = conn.execute(
            """SELECT i.*, r.url, r.description, r.language, r.stars AS repo_stars,
                      r.forks, r.repo_created_at, r.topics AS repo_topics
               FROM gh_radar_insights i
               JOIN gh_radar_repos r ON r.full_name = i.full_name
               WHERE NOT EXISTS (SELECT 1 FROM gh_radar_exclusions e
                                 WHERE e.full_name = i.full_name)
               ORDER BY i.created_at DESC, i.id DESC"""
        ).fetchall()
        seen: set[str] = set()
        out: list[dict] = []
        for row in rows:
            p = dict(row)
            if p["full_name"] in seen:
                continue
            seen.add(p["full_name"])
            p["stars"] = p.get("repo_stars") or p.get("stars") or 0
            p["verdict_label"] = VERDICT_LABEL.get(p.get("verdict"), p.get("verdict") or "观察")
            p["url_path"] = f"{self.base_path}/repos/{p['full_name']}/"
            try:
                p["topics"] = json.loads(p.get("repo_topics") or "[]")
            except (TypeError, ValueError):
                p["topics"] = []
            out.append(p)
        return out

    def _cards(self, opps: list[dict]) -> list[dict]:
        out = []
        for o in opps:
            c = dict(o)
            c["href"] = f"{self.base_path}/opportunities/{o['slug']}/"
            out.append(c)
        return out

    def build(self, dist: Path) -> dict:
        if dist.exists():
            for item in dist.iterdir():
                if item.name == ".git":
                    continue
                shutil.rmtree(item) if item.is_dir() else item.unlink()
        dist.mkdir(parents=True, exist_ok=True)

        conn = self.repo.conn
        issues = daily_store.list_issues(conn)
        stats = daily_store.site_stats(conn)
        topics = daily_store.list_topics(conn, limit=14)

        # 载入每期完整内容
        bundles: list[dict] = []
        all_opps: list[dict] = []
        for iss in issues:
            b = daily_store.get_issue(conn, iss["issue_date"])
            if not b:
                continue
            b["cards"] = self._cards(b["opps"])
            b["groups"] = [
                {"cat": cat, "cards": [c for c in b["cards"] if c["category"] == cat["key"]]}
                for cat in CATEGORIES if any(c["category"] == cat["key"] for c in b["cards"])
            ]
            bundles.append(b)
            all_opps.extend(b["opps"])

        latest = bundles[0] if bundles else None

        projects = self._load_projects(conn)
        board = self.repo.radar_growth_board()[:60]

        # 首页
        self._render(
            "index.html", dist / "index.html",
            latest=latest, latest_cards=self._cards(latest["opps"]) if latest else [],
            latest_groups=latest["groups"] if latest else [],
            recent_issues=bundles[1:4],
            issues=issues, stats=stats, topics=topics,
            projects=projects[:3],
        )

        # 开源项目灵感列表（独立开发延伸阅读）
        self._render("projects.html", dist / "projects" / "index.html",
                     projects=projects, board=board)

        # 全部期数
        self._render("issues.html", dist / "issues" / "index.html",
                     issues=issues, bundles=bundles)

        # 单期页
        for b in bundles:
            self._render("issue_detail.html", dist / "issues" / b["issue_date"] / "index.html",
                         issue=b, groups=b["groups"], cards=b["cards"])

        # 单条机会详情页
        for b in bundles:
            codes = [o["slug"] for o in b["opps"]]
            for idx, o in enumerate(b["opps"]):
                prev_o = b["opps"][idx - 1] if idx > 0 else None
                next_o = b["opps"][idx + 1] if idx + 1 < len(b["opps"]) else None
                related_raw = [x for x in daily_store.list_opportunities(
                    conn, category=o["category"], limit=6) if x["slug"] != o["slug"]][:4]
                self._render(
                    "opportunity.html", dist / "opportunities" / o["slug"] / "index.html",
                    o=o, card=self._cards([o])[0], prev=prev_o, next=next_o,
                    related=self._cards(related_raw),
                    same_issue=b,
                )

        # 分类页
        for cat in CATEGORIES:
            cat_opps = daily_store.list_opportunities(conn, category=cat["key"], limit=200)
            self._render("category.html", dist / "categories" / cat["key"] / "index.html",
                         cat=cat, cards=self._cards(cat_opps))

        # 专题页
        self._render("topics.html", dist / "topics" / "index.html",
                     topics=daily_store.list_topics(conn, limit=200))
        for t in daily_store.list_topics(conn, limit=200):
            t_opps = daily_store.list_opportunities(conn, topic_slug=t["slug"], limit=200)
            self._render("topic.html", dist / "topics" / t["slug"] / "index.html",
                         topic=t, cards=self._cards(t_opps))

        # 30 天复盘账本
        due = daily_store.reviews_due(conn)
        self._render("reviews.html", dist / "reviews" / "index.html",
                     due=self._cards(due) if due else [])

        # 方法 / 隐私 / 订阅（邮件订阅筹备页）
        self._render("about.html", dist / "about" / "index.html", stats=stats)
        self._render("privacy.html", dist / "privacy" / "index.html")
        self._render("subscribe.html", dist / "subscribe" / "index.html")

        # GitHub 项目库（保留旧雷达仓库页）
        repo_pages = 0
        rows = conn.execute(
            """SELECT r.* FROM gh_radar_repos r
               WHERE NOT EXISTS (SELECT 1 FROM gh_radar_exclusions e
                                 WHERE e.full_name = r.full_name)"""
        ).fetchall()
        for row in rows:
            snaps = self.repo.radar_snapshots(row["full_name"])
            insights = [dict(i) for i in conn.execute(
                "SELECT * FROM gh_radar_insights WHERE full_name = ? ORDER BY created_at DESC",
                (row["full_name"],)).fetchall()]
            owner, name = row["full_name"].split("/", 1)
            self._render(
                "repo.html", dist / "repos" / owner / name / "index.html",
                repo_row=dict(row), snaps=snaps,
                spark=sparkline_svg([s["stars"] for s in snaps], width=560, height=120),
                insights=insights)
            repo_pages += 1

        # sitemap / robots
        self._render("sitemap.xml", dist / "sitemap.xml",
                     urls=[self._url(p, dist) for p in self.written])
        (dist / "robots.txt").write_text(
            f"User-agent: *\nAllow: /\nDisallow: /email/\nSitemap: {self.base_url}/sitemap.xml\n",
            encoding="utf-8")

        # 静态资源
        assets = dist / "assets"
        assets.mkdir(exist_ok=True)
        shutil.copy2(TEMPLATE_DIR / "style.css", assets / "style.css")
        if (TEMPLATE_DIR / "og.png").is_file():
            shutil.copy2(TEMPLATE_DIR / "og.png", assets / "og.png")
        (dist / "favicon.svg").write_text(FAVICON_SVG, encoding="utf-8")

        pages = len(self.written)
        log.info("站点生成完成：%d 页（%d 期、%d 条机会、%d 个项目页）→ %s",
                 pages, len(bundles), len(all_opps), repo_pages, dist)
        return {"pages": pages, "issues": len(bundles), "opportunities": len(all_opps),
                "repo_pages": repo_pages}


def git_push(dist: Path, message: str) -> bool:
    """dist 作为 git 工作区提交并推送（触发 Pages/Vercel 部署）。"""
    try:
        subprocess.run(["git", "-C", str(dist), "add", "-A"], check=True,
                       capture_output=True, timeout=120)
        subprocess.run(["git", "-C", str(dist), "commit", "-m", message],
                       capture_output=True, timeout=120)
        result = subprocess.run(["git", "-C", str(dist), "push"],
                                capture_output=True, text=True, timeout=180)
        if result.returncode != 0:
            log.error("git push 失败：%s", result.stderr[-300:])
            return False
        log.info("已推送到远端，等待托管平台自动部署")
        return True
    except (subprocess.SubprocessError, FileNotFoundError) as exc:
        log.error("git 操作失败：%s", exc)
        return False
