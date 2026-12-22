"""静态站点生成器（V0.4）：把雷达数据渲染为可公开部署的静态网站。

定位：GOI Web 层是私有管理后台（127.0.0.1），site/ 生成的是公开内容站——
读 gh_radar_insights / gh_radar_snapshots，渲染 HTML + RSS + sitemap 到 dist/，
推送到 GitHub 仓库后由 Cloudflare Pages / Vercel 自动部署。零新增依赖（复用 Jinja2）。
"""
