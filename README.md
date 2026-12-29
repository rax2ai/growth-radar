# 机会信号 V0.4.1（原 GOI · 全球需求与产品机会发现系统）

> 版本：V0.4.1（2026-12-21）— 新增**无服务器部署方案**（`deploy/github_actions/`）：整条雷达管道（collect→analyze→sitegen）跑在 GitHub Actions 免费 runner 上，雷达数据库 `data/radar.db` 随仓库存续实现跨周增速差分，生成的 dist/ 提交回仓库触发 Pages/Vercel 部署。适合没有服务器的场景，月成本 0 元。搭建步骤见 `deploy/github_actions/README.md`。
> V0.4（2026-12-21）— 新增**公开内容站生成器**（`sitegen/`）：把雷达数据渲染为纯静态网站（首页/期号归档/单期/单项目页含 star 曲线/专题/30 天复盘/About/Privacy + RSS/sitemap/robots），`python main.py sitegen [--push]` 一键生成并推送，配合 GitHub 仓库 + Cloudflare Pages/Vercel 实现零成本公开上线；订阅走 MailerLite 免费版嵌入表单（`sitegen/templates/subscribe.html`）。剔除名单内容一律不外发；模板渲染全量 autoescape。部署步骤见 `deploy/SITE.md`。注：包目录名是 `sitegen/`（`site` 与 Python 内置模块重名）。
> V0.3.2（2026-11-19）— 雷达剔除支持**批量操作**：/radar 增速榜改为勾选 + 一键批量剔除（支持全选、共用原因）；CLI `radar-exclude` 支持一次传多个仓库；批量写入为单事务。修复 FastAPI 同名多值表单字段解析问题（改为手动 request.form().getlist）。
> V0.3.1（2026-11-19）— 雷达新增**剔除名单**：对无副业参考价值的项目（如 linux kernel、spring framework 等成熟基础设施）一键剔除，剔除后不再采集快照、不入增速榜、不参与分析；Web /radar 页与 CLI（`radar-exclude` / `radar-include`）均可操作，误剔可恢复。
> V0.3（2026-11-14）— 新增 **GitHub 高增长项目雷达**（`radar/`）：按 star 区间分桶轮询 + 新仓库捕捉，每周快照差分计算 star 周增速，对高增长项目做"副业启发"五问分析（解决的问题/为什么现在火/形态可迁移点/盲区切入口/单人可行性）。定位与需求管道互补：需求管道从痛点出发，雷达从已被验证的成功案例出发。新增 CLI `radar-collect` / `radar-analyze`、Web `/radar` 页面、周报雷达板块、定时任务支持。配置见 `config/sources.yaml` 的 `github_radar` 段。
> V0.2.3（2026-11-05）— 修复：①GitHub 采集器跟随 301 重定向（仓库改名后旧路径跳转 repositories/{id}），单仓库失败不再清零整个来源；②F5Bot IMAP 登录后主动发送 ID 命令（RFC 2971），修复网易 163/126 邮箱 "command SEARCH illegal in state AUTH" 故障，并显式检查 SELECT 结果。
> V0.2.2（2026-11-05）— 修复：①适配新版 Starlette 的 TemplateResponse 参数顺序；②LLM 故障韧性：聚类/评估/竞品分析在单次 LLM 调用失败（输出损坏、网络故障）时自动回退启发式或跳过该条，不再中断整个批次；HTTP 错误统一收敛为 LLMError；JSON 解析增加首尾杂质抢救；解析失败日志附带 finish_reason 便于排障。

> 个人自用的 AI 需求证据分析器。方案文档：《GOI_全球需求与产品机会发现系统_方案规划_V2.1.md》
>
> 核心模式：全球需求发现 + AI 辅助分析 + 人工验证。系统是"需求证据分析器"，不是"创业点子生成器"。

## 功能概览（对应方案 §16.1）

| 能力 | 命令 | 说明 |
|---|---|---|
| 多源采集 | `collect` | Hacker News 官方 API / GitHub Issues / RSS（Discourse 社区等）/ F5Bot 邮件告警 |
| 人工录入 | `add-url` | Reddit Pro 巡检发现的高价值帖，手动录入 |
| 需求识别 | `analyze` | LLM 或离线启发式识别需求信号、提取结构化痛点 |
| 需求聚类 | `cluster` | 相似需求召回与合并（不确定时不强行合并） |
| 竞品分析 | `analyze-competitors` | 需配置 LLM |
| 机会评分 | `evaluate` | 需求价值 × 个人开发适配双评分（§9），含独立来源硬规则 |
| 每周报告 | `report` | Markdown 机会报告，证据可回溯 |
| 全流程 | `run` | 以上一次跑完 |
| 反馈闭环 | `feedback` | 人工判断持久化，避免重复研究 |
| 高增长雷达 | `radar-collect` | 分桶轮询 GitHub Search API + star 快照（每周一次，建议配 GITHUB_TOKEN） |
| 雷达分析 | `radar-analyze` | 对本周高增长项目做副业启发五问分析（LLM / 离线模板兜底） |
| 内容站生成 | `sitegen` | 渲染公开静态站到 sitegen/dist，`--push` 推送触发 Pages/Vercel 部署 |

**双模式运行**：配置 `LLM_API_KEY` 走 LLM 深度分析；不配置则自动降级为离线启发式（零成本跑通全流程，评分置信度标记为 low）。

## 环境要求

- Windows 10/11 + Python 3.11+（开发环境：Python 3.12 验证通过）
- 无服务器依赖：SQLite 本地数据库，任务计划程序即可定时

## 快速开始（Windows）

```powershell
# 1. 创建虚拟环境
py -m venv .venv
.venv\Scripts\activate

# 2. 安装依赖
pip install -r requirements.txt

# 3. 配置（可选）
copy .env.example .env
# 编辑 .env：填入 LLM_API_KEY / GITHUB_TOKEN / F5BOT_IMAP_*（不填也能运行）

# 4. 离线演示（验证安装，无需任何密钥）
py main.py seed-demo      # 载入 6 条演示文档
py main.py import-eml     # 解析示例 F5Bot 告警邮件
py main.py run            # 全流程：分析→聚类→评分→周报
py main.py status         # 查看系统概况
# 周报输出在 reports\ 目录

# 5. 运行单元测试
pytest tests/ -q          # 预期 52 passed
```

## Web 模式（V0.2）

```powershell
py main.py web                 # 默认 127.0.0.1:8000
py main.py web --port 8080
```

- **首次访问**自动进入 `/setup` 创建管理员账号（密码 ≥10 位，PBKDF2 哈希存储于数据库，不落明文）。
- 登录后可用页面：
  - **仪表盘**：系统统计、定时任务下次运行时间、最近任务
  - **运行**：手动触发 collect / analyze / cluster / evaluate / analyze-competitors / report / run，实时日志轮询
  - **定时任务**：每个任务的频率 Web 可配（每 N 小时 / 每天 / 每周定时），配置持久化，重启自动恢复
  - **机会**：评分卡片 + 证据回溯 + 人工反馈（有价值/待观察/重复/无价值）
  - **证据**：原始文档浏览与来源过滤
  - **报告**：周报在线阅读（Markdown 渲染）
  - **配置**：四个 YAML 在线编辑（语法校验 + 自动备份 .bak）
  - **环境变量**：.env 在线编辑（LLM/GitHub/F5Bot/密钥），保存即生效

CLI 全部子命令在 Web 模式下依然可用，两者共用同一数据库。

## 部署到 ECS

以 Ubuntu + Caddy（自动 HTTPS）为例：

```bash
# 1. 服务器上准备代码与环境
sudo mkdir -p /opt && sudo cp -r goi /opt/goi
sudo useradd -r -s /usr/sbin/nologin goi || true
cd /opt/goi
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
sudo chown -R goi:goi /opt/goi

# 2. 注册 systemd 服务（GOI 只监听本机 127.0.0.1:8000）
sudo cp deploy/goi.service /etc/systemd/system/
sudo systemctl enable --now goi
systemctl status goi

# 3. Caddy 反向代理（自动签发 HTTPS；把域名换成你的）
sudo apt install caddy
sudo cp deploy/Caddyfile /etc/caddy/Caddyfile   # 编辑域名后
sudo systemctl reload caddy
```

**安全基线（务必执行）**：

1. 服务只绑 `127.0.0.1`，公网仅暴露 Caddy 的 443；安全组/防火墙只放行 80/443。
2. 在「环境变量」页设置强随机 `GOI_SECRET_KEY`（Session 签名密钥；不设置则每次重启后需重新登录）。
3. 管理员密码使用高强度口令；`/login` 已在 Caddy 配置中限流（10 次/分钟/IP）。
4. 定期备份 `data/goi.db`（含全部证据、分析结果与 Web 配置）；`.env` 单独保管。
5. 升级代码后 `sudo systemctl restart goi`，定时任务配置存于数据库、不丢失。

## 真实采集

```powershell
# 编辑 config\sources.yaml：开启/关闭来源、调整 GitHub 仓库与 RSS feed
py main.py collect                    # 采集全部启用来源
py main.py collect --source github    # 只采集指定来源
py main.py run --limit 50             # 采集+分析+聚类+评分+报告（限 50 条）

# Reddit Pro 巡检发现高价值帖后手动录入（§10.2 每周节奏）
py main.py add-url "https://www.reddit.com/r/xxx/comments/..."
py main.py add-url "https://..." --text "抓取失败时粘贴正文"
```

## 定时运行（Windows 任务计划程序）

```
程序: C:\path\to\goi\.venv\Scripts\python.exe
参数: main.py run
起始于: C:\path\to\goi
触发器: 每天 1 次（采集分析）；report 可单独设每周一次
```

Linux/macOS 用 cron：`0 7 * * * cd /path/to/goi && .venv/bin/python main.py run`

## 配置说明

| 文件 | 内容 |
|---|---|
| `config/sources.yaml` | 数据源清单、授权状态、失效预案（§4）。**Reddit API 槽位默认关闭**（申请通道已于 2026-10-31 关闭） |
| `config/keywords.yaml` | 主题关键词、F5Bot 告警词、需求信号句式（启发式引擎的词表） |
| `config/scoring.yaml` | 双评分模型权重与初筛阈值（§9） |
| `config/budget.yaml` | LLM 月度预算上限、单文档调用上限（§12.2） |

## 数据治理（§7.7，务必阅读）

- 原始证据（`documents`）与 AI 推断（`pain_points`/`opportunities`）分表存储，报告结论可回溯原始链接。
- `documents.ingestion_method` 记录每条数据的进入方式（api/rss/email_alert/manual/archive_import），用于合规审计。
- **Reddit 相关**：不使用 .rss（2026-11-13 停用）、不做无凭证抓取；历史 dump 数据标记 `archive_import`，禁训练、禁再分发，仅内部分析。
- 商业化前重新审核每个来源的数据许可（§15.4）。

## 已知限制（V0.1 边界）

1. 离线启发式聚类基于词重叠，偏保守（宁缺毋滥，§8.3 原则）；配置 LLM 后聚类质量显著提升。
2. 竞品分析仅 LLM 模式可用；离线模式记录待办。
3. 周报为确定性模板直出（保证证据可审计）；LLM 叙述层留待 V0.2。
4. 评分是辅助排序工具，不是市场预测模型（§9.3）——`interview` 档机会必须经人工访谈验证。

## 项目结构

```
goi/
├── config/          # 数据源、关键词、评分、预算
├── collectors/      # hackernews / github / rss / f5bot / manual_entry
│                    # + reddit_api（预留槽位）/ reddit_archive（历史dump）
├── radar/           # GitHub 高增长雷达（V0.3）：collector 分桶轮询+快照 / analyzer 副业启发分析
├── sitegen/         # 公开内容站生成器（V0.4）：templates + generator，输出静态站到 dist/
├── pipeline/        # normalize / deduplicate / language / quality_filter
├── intelligence/    # extraction / classification / clustering / competitor / opportunity
│   └── llm/         # 多供应商 LLM 抽象 + 预算守卫
├── prompts/         # 6 个分析任务 Prompt（§8）
├── storage/         # SQLite + FTS5、Pydantic 模型、Repository
├── reporting/       # 周报生成 + 模板
├── tests/           # 43 个单元与端到端测试（含雷达 7 个）
├── demo/            # 演示数据与示例 F5Bot 邮件
├── reports/         # 周报输出目录
└── main.py          # CLI 入口
```
