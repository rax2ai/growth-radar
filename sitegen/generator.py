"""静态站点生成：雷达数据 → HTML/RSS/sitemap 输出到 dist 目录。

设计要点：
- 零新增依赖：复用 Jinja2（autoescape 开启，防 README 内容注入）
- dist 目录即 git 工作区：渲染前清理除 .git 外的所有内容，
  sitegen --push 直接 add/commit/push，触发 Pages/Vercel 自动部署
- 全部 URL 为目录式（/issues/2026-W51/），与主流静态托管约定一致
- 剔除名单（gh_radar_exclusions）的内容一律不输出（Repository 层已过滤）
"""
from __future__ import annotations

import logging
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from jinja2 import Environment, FileSystemLoader, select_autoescape

from storage.repository import Repository

log = logging.getLogger("goi.site")

TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"

_VERDICT_LABEL = {"build_adjacent": "🛠 Build adjacent", "watch": "👀 Watch", "skip": "⏭ Skip"}


def sparkline_svg(points: list[int], width: int = 240, height: int = 48) -> str:
    """把 star 序列画成内联 SVG 折线（零前端依赖）。"""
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


def _review_outcome(stars_then: int | None, stars_now: int | None) -> tuple[str, str]:
    """30 天复盘判定：涨 >20% 为命中，±5% 内为持平，其余为未命中。"""
    if not stars_then or stars_now is None:
        return "⏳ pending", "pending"
    if stars_now >= stars_then * 1.2:
        return "🎯 confirmed", "hit"
    if stars_now <= stars_then * 1.05:
        return "❌ missed", "miss"
    return "➖ flat", "flat"


class SiteGenerator:
    def __init__(self, repo: Repository, config: dict):
        self.repo = repo
        self.cfg = config.get("site", {})
        self.subscribe_cfg = config.get("subscribe", {})
        self.base_url = self.cfg.get("base_url", "").rstrip("/")
        # 子路径部署支持（如 GitHub Pages 项目站 https://user.github.io/repo/）：
        # 从 base_url 的路径部分推导前缀，模板内链统一加 {{ base_path }}。
        self.base_path = urlparse(self.base_url).path.rstrip("/")
        self.now = datetime.now(timezone.utc)
        self.env = Environment(
            loader=FileSystemLoader(str(TEMPLATE_DIR)),
            autoescape=select_autoescape(("html", "xml")),
        )
        self.env.globals.update(
            site_name=self.cfg.get("name", "GitHub Growth Radar"),
            tagline=self.cfg.get("tagline", ""),
            base_url=self.base_url,
            base_path=self.base_path,
            subscribe_embed=self.subscribe_cfg.get("embed_html", "").strip(),
            generated_at=self.now.strftime("%Y-%m-%d %H:%M UTC"),
            verdict_label=_VERDICT_LABEL,
        )
        self.written: list[str] = []  # 相对路径清单（sitemap 用）

    # ---------- 渲染辅助 ----------

    def _render(self, template: str, out: Path, **ctx):
        html = self.env.get_template(template).render(**ctx)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(html, encoding="utf-8")
        self.written.append(out)

    def _url(self, path: Path, dist: Path) -> str:
        """dist 内文件 → 公开 URL（目录式）。"""
        r = path.relative_to(dist)
        if r.name == "index.html":
            r = r.parent
        s = "" if str(r) in (".", "") else str(r).replace("\\", "/").strip("/")
        return f"{self.base_url}/{s}/" if s else f"{self.base_url}/"

    # ---------- 各页面 ----------

    def _insight_cards(self, rows) -> list[dict]:
        cards = []
        for ins in rows:
            snaps = self.repo.radar_snapshots(ins["full_name"])
            cards.append({
                "ins": ins,
                "spark": sparkline_svg([s["stars"] for s in snaps]),
                "repo_path": f"{self.base_path}/repos/{ins['full_name']}/",
            })
        return cards

    def build(self, dist: Path) -> dict:
        if dist.exists():
            # 清理旧产物但保留 .git（dist 即 git 工作区）
            for item in dist.iterdir():
                if item.name == ".git":
                    continue
                shutil.rmtree(item) if item.is_dir() else item.unlink()
        dist.mkdir(parents=True, exist_ok=True)

        weeks = self.repo.radar_weeks()
        latest_week = weeks[0] if weeks else None
        stats = self.repo.radar_stats_site()

        # 首页：最新一期 + 统计
        latest_cards = self._insight_cards(
            self.repo.radar_insights(week=latest_week, limit=50)) if latest_week else []
        self._render("index.html", dist / "index.html",
                     cards=latest_cards, latest_week=latest_week,
                     weeks=weeks, stats=stats)

        # 期号归档 + 单期
        self._render("issues.html", dist / "issues" / "index.html", weeks=weeks)
        for week in weeks:
            cards = self._insight_cards(self.repo.radar_insights(week=week, limit=100))
            self._render("issue_detail.html", dist / "issues" / week / "index.html",
                         week=week, cards=cards, is_latest=(week == latest_week))

        # 单项目页
        repo_pages = 0
        for row in self.repo.conn.execute(
                """SELECT r.* FROM gh_radar_repos r
                   WHERE NOT EXISTS (SELECT 1 FROM gh_radar_exclusions e
                                     WHERE e.full_name = r.full_name)""").fetchall():
            snaps = self.repo.radar_snapshots(row["full_name"])
            insights = [i for i in self.repo.conn.execute(
                "SELECT * FROM gh_radar_insights WHERE full_name = ? ORDER BY created_at DESC",
                (row["full_name"],)).fetchall()]
            owner, name = row["full_name"].split("/", 1)
            self._render(
                "repo.html", dist / "repos" / owner / name / "index.html",
                repo_row=row, snaps=snaps,
                spark=sparkline_svg([s["stars"] for s in snaps], width=560, height=120),
                insights=insights)
            repo_pages += 1

        # 专题（按语言聚合）
        topics: dict[str, list] = {}
        for row in self.repo.radar_insights(limit=1000):
            lang = row["language"] or "Other"
            topics.setdefault(lang, []).append(row)
        topics = dict(sorted(topics.items(), key=lambda kv: -len(kv[1])))
        self._render("topics.html", dist / "topics" / "index.html", topics=topics)

        # 30 天复盘
        reviews = []
        for r in self.repo.radar_reviews(days=30):
            label, key = _review_outcome(r["stars_then"], r["stars_now"])
            reviews.append({"row": r, "label": label, "key": key})
        self._render("reviews.html", dist / "reviews" / "index.html", reviews=reviews)

        # 关于 / 隐私
        self._render("about.html", dist / "about" / "index.html", stats=stats)
        self._render("privacy.html", dist / "privacy" / "index.html")

        # RSS / sitemap / robots
        rss_items = [(w, self.repo.radar_insights(week=w, limit=1)) for w in weeks[:20]]
        self._render("rss.xml", dist / "rss.xml", rss_items=rss_items)
        self._render("sitemap.xml", dist / "sitemap.xml",
                     urls=[self._url(p, dist) for p in self.written])
        (dist / "robots.txt").write_text(
            f"User-agent: *\nAllow: /\nSitemap: {self.base_url}/sitemap.xml\n",
            encoding="utf-8")

        assets = dist / "assets"
        assets.mkdir(exist_ok=True)
        shutil.copy2(TEMPLATE_DIR / "style.css", assets / "style.css")

        pages = len(self.written)
        log.info("站点生成完成：%d 页（%d 期、%d 项目页）→ %s",
                 pages, len(weeks), repo_pages, dist)
        return {"pages": pages, "issues": len(weeks), "repo_pages": repo_pages}


def git_push(dist: Path, message: str) -> bool:
    """dist 作为 git 工作区提交并推送（触发 Pages/Vercel 部署）。"""
    try:
        subprocess.run(["git", "-C", str(dist), "add", "-A"], check=True,
                       capture_output=True, timeout=120)
        # 无变更时 commit 会返回非零，属正常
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
