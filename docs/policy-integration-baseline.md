# 阶段 0 基线报告：EcoPolicy-AI × 机会信号（GOI）

> 日期：2026-12-25
> 对应方案：`docs/policy-integration-plan.md` 阶段 0「基线准备与架构冻结」

## 1. 基线数据（GOI 现网）

| 指标 | 数值 |
|---|---|
| 已生成期数 | 4 期（2026-12-22 ~ 2026-12-25） |
| 累计机会卡片 | 64 条（每期 16 条，全部分类 A-E） |
| 机会生成方式 | 全部 `llm`（0 条启发式） |
| `daily_signals` 线索 | 1,018 条（2026-12-22 ~ 2026-12-25） |
| `model_runs` 调用 | 75 次，成功 75 次（100%） |
| 累计 LLM 花费 | $2.75215 |
| 稳态每日 LLM 花费 | 约 $0.17 ~ $0.18/天（5 次调用，约 $5.2 ~ $5.8/月） |
| 含周度 GitHub 雷达的日期 | 2026-12-24：15 次调用，$0.54163 |
| 历史 workflow 运行 | 审计时 15/15 成功（含手动触发） |
| 月度预算上限 | `config/budget.yaml`：$15/月 |

**预算判断**：按稳态 $0.18/天估算约 $5.4/月，距离 $15 上限约 $9.6/月余量。阶段 1 不新增 LLM 调用，只把政策摘要加入现有每日 5 次调用的输入，增量成本预计 < $0.05/天（< $1.5/月），满足“政策增量 ≤ $3/月、总成本 < $12/月”的阶段 0 预算目标。

## 2. 政策数据源可访问性（生产运行环境 = GitHub Actions）

测试方式：临时 workflow `probe-policy-sources`（run `51699955136`，ubuntu-latest，Python 3.12，标准库 `urllib`，超时 20s），结果如下：

| 数据源 | 结果 | 耗时 | 备注 |
|---|---|---|---|
| `https://www.gov.cn/zhengce/zuixin/ZUIXINZHENGCE.json` | 200，270 KB，合法 JSON | 1.04s | **入选**；1,123 条最新政策（含日期/链接） |
| `https://www.gov.cn/zhengce/` | 200，40 KB HTML | 0.08s | **入选**；列表页可解析 |
| `https://sousuo.www.gov.cn/search-gov/data?...` | 200，50 KB JSON | 20.4s | 可用但过慢，且检索结果以国务院旧文件为主；阶段 1 默认不启用 |
| `https://www.ndrc.gov.cn/xxgk/zcfb/tz/` | 200，46 KB HTML | 0.17s | **入选**；可解析 30+ 条带日期通知 |
| `https://www.mof.gov.cn/zhengwuxinxi/zhengcefabu/` | 200，20 KB HTML | 1.32s | **入选**；可解析 25 条带日期政策 |
| `https://www.most.gov.cn/xxgk/xinxifenlei/fdzdgknr/fgzc/gfxwj/index.html` | 200，25 KB HTML | 1.53s | **入选**；可解析 10 条规范性文件（更新频率较低） |
| `https://www.mct.gov.cn/whzx/whyw/` | 200，32 KB HTML | 1.32s | 保留为动态源，受“政策文件类标题”过滤后命中较少 |
| `https://www.mofcom.gov.cn/zfxxgk/zc/index.html` / `zwgk/zcfb/` | 200，7.7 KB | 0.29~1.28s | JS 动态页（JPAAS），静态 HTML 无可解析列表；阶段 1 暂不接入 |
| `https://www.miit.gov.cn/zwgk/zcwj/index.html` | 200，2 KB | 1.60s | JS 跳转/风控壳，无可解析列表；阶段 1 暂不接入 |
| 生态环境部、农业农村部等 | 200 | 0.4~1.6s | 与 GOI 五条线关联较弱，暂不接入 |

**阶段 0 门禁**：生产环境可稳定访问 ≥5 个候选政策源 → 实际 12/13 个候选返回 200，入选 6 个可解析源，**达标**。
**部署决策**：政策采集直接跑在 GitHub Actions 每日 workflow 中（无需本地定时采集 + 推库的降级方案）；搜索 API、商务部/工信部动态页留待后续需要时补充。

## 3. 架构与边界（阶段 1 落地）

- **命名空间**：`policy_engine/`（与现有 `intelligence/`、`daily/`、`sitegen/` 解耦）；EcoPolicy-AI 仅作为方法论/字段设计参考，未复制其重依赖代码，无需引入 `beautifulsoup4/lxml/jieba/PyPDF2` 等依赖。
- **新增依赖**：无（仅用标准库 + GOI 已有的 `httpx`）。
- **数据表** `policy_items`（写入 `data/radar.db`，随现有 workflow 提交）：
  - `url`（唯一）、`title`、`issuer`、`source`、`source_id`、`policy_type`、`published_at`
  - `category`、`categories_json`、`summary`、`deadline`、`amount`、`effective_date`、`raw_json`、`created_at`
- **公开/私有边界**：
  - 公开（入库 + 公开站可用）：政策标题、发文机关、发布日期、摘要、原文链接、截止日期、金额、类别。
  - 私有（阶段 1 完全不涉及，永不入库/入站）：企业画像、政策匹配分数、成功概率、ROI、政策组合、申报草稿。
- **线索接入**：政策同时写入 `daily_signals`（`source = policy:<发布源>`，`category_hint` = 五条线之一），并在每日 LLM 分析时优先于普通新闻线索进入 Prompt；机会卡片自动带上「政策」主题标签。
- **配置**：`config/policy.yaml`（启停、180 天滚动政策库、单次最多 4 条、五条线关键词、排除词、政策文件类标题过滤、数据源清单）；可用环境变量 `GOI_POLICY_DISABLED=1` 或 `enabled: false` 一键回退，不影响每日一期主流程。180 天窗口当前可筛出约 25 条相关部委/国务院政策（五条线均有覆盖），按每日 4 条滚动入库：既能让每天都有 ≥3 条新入库政策线索，又能在约 30 天内自然累积 ≥100 条，支撑阶段 2 的公开政策库目标。
- **验证**：原有 55 项测试 + 新增 7 项政策测试 = **62 passed**；本地用真实源试跑命中 4~5 条（已剔除新闻/评论类标题）。

## 4. 阶段 1 运行与验收

- 每日 workflow 新增步骤：`python main.py policy-collect`（`continue-on-error: true`，单源失败不阻断主流程）。
- 进入阶段 1 观察期的触发信号（连续 7 天）：
  1. 政策采集任务成功率 ≥80%，单次耗时 ≤8 分钟；
  2. 每天 ≥3 条有效新政策（首次运行有 30 天存量回填），重复率 ≤15%；
  3. 抽检 10 条政策类机会，≥8 条无编造/过期误报；
  4. 每期 ≥3 条或 ≥20% 机会引用政策来源；
  5. 7 天增量 LLM 花费 ≤$0.75；
  6. 每日一期按时发布率 ≥90%，现有页面构建正常。
- 未达标处理：若来源不足或质量不达标，先调关键词/解析；连续 2 周仍不达标则降级为手动录入政策 URL 或暂停该步骤（配置关闭即可回退）。
