# 无服务器部署方案（GitHub Actions 版）

适用场景：没有可用服务器。整条雷达管道跑在 GitHub Actions 免费 runner 上，
数据库随仓库存续，部署由 Pages/Vercel 自动完成。**月成本 0 元。**

## 架构

```
GitHub 仓库（唯一资产，公开）
├── GOI 代码（main.py、radar/、sitegen/ …）
├── .github/workflows/weekly_radar.yml   ← 每周定时跑管道
├── data/radar.db                         ← 雷达数据库（随仓库提交，跨周累积快照）
└── dist/                                 ← 生成的静态站（Pages/Vercel 发布这个目录）

每周六：Actions runner 拉快照 → LLM 分析 → 渲染站点 → 提交 dist/ + data/radar.db
        → push 触发 Cloudflare Pages / Vercel 自动部署
```

## 搭建步骤

**1. 建仓库并上传 GOI 代码**

新建公开仓库（如 `growth-radar`），把本项目代码推上去（不要传 `.env`、
`data/goi.db`——`.gitignore` 已排除）。把本目录的 `weekly_radar.yml` 放到
仓库的 `.github/workflows/` 下。

**2. 配置密钥**

仓库 → Settings → Secrets and variables → Actions：
- **Secrets**：`LLM_API_KEY`（你的 LLM key）
- **Variables**（可选）：`LLM_BASE_URL`（如 `https://api.deepseek.com/v1`）、
  `LLM_MODEL_MAIN`（如 `deepseek-chat`）——不配则用 `.env.example` 默认

`GITHUB_TOKEN` 无需配置：Actions 自动注入，同仓库 1000 次/小时足够。

**3. 初始化雷达数据库**

第一次运行前先在本地生成空库并提交（或直接在 Actions 页面手动触发一次，
`init_db` 会自动建表，首次 collect 只写一条快照、无增速属正常）：

```bash
GOI_DB_PATH=data/radar.db python main.py init-db
git add data/radar.db && git commit -m "init radar db" && git push
```

**4. 接托管平台**

- Cloudflare Pages（推荐）：连仓库，Build command 留空，Output directory = `dist`；
- Vercel：Import 仓库，Framework = Other，Root Directory 无需改，
  在设置里把 Output Directory 改为 `dist`；
- 绑定你的域名（CNAME），HTTPS 自动签发。

**5. 改站点配置**

编辑仓库里的 `config/site.yaml`：`base_url` 改成正式域名；订阅表单配置见
`docs/email-subscription.md` 与 `sitegen/templates/subscribe.html`。

**6. 验证**

Actions 页面手动触发一次 `weekly-radar`，全部绿勾后检查：
- 仓库出现 `weekly radar YYYY-MM-DD` 提交；
- Pages/Vercel 重新部署，线上首页出现内容。

## 运维要点

- **节奏**：cron 已设每周六北京 09:00；免费档 cron 可能延迟几十分钟，周刊场景无感。
- **额度**：公开仓库 Actions 免费额度近乎不限；每次运行约 5~10 分钟。
- **数据库**：`data/radar.db` 只含雷达三张表，长期也在 MB 级，不会撑爆仓库；
  **不要**把本地 `data/goi.db`（含需求管道全部数据）传上来。
- **剔除项目**：在本地或任何能跑 GOI 的机器上执行
  `GOI_DB_PATH=data/radar.db python main.py radar-exclude owner/repo`，
  然后把 radar.db 提交推送即可；剔除后下次生成自动过滤。
- **LLM 预算**：Actions 里预算守卫同样生效（`config/budget.yaml` 的
  monthly_limit_usd），超支自动停止分析、只发榜单。

## 与有服务器方案的差异

| | Actions 方案（本文件） | ECS 方案（deploy/SITE.md） |
|---|---|---|
| 成本 | 0 | ECS 费用 |
| 数据库 | data/radar.db 随仓库 | 本地 goi.db |
| 调度 | Actions cron | APScheduler |
| 内容审阅 | 无（全自动发布） | 可先生成审阅再推送 |
| 管理后台 | 无（剔除靠 CLI + 提交 DB） | 完整 Web 后台 |
