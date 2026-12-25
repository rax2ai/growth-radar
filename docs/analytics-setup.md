# 网站访问统计配置记录（GA4）

> 日期：2026-12-25

## Google Analytics 4

- 账号：`giay.top`（账号 ID `421921399`）
- 登录入口：https://analytics.google.com/

| 站点 | GA4 媒体资源 | 媒体资源 ID | 数据流 ID | 衡量 ID |
|---|---|---|---|---|
| 机会信号 `https://goi.giay.top/` | 机会信号 GOI | 571583564 | 16622950339 | `G-F67KF3DHYT` |
| FormThread `https://formthread.giay.top/` | FormThread | 571565853 | 16622927375 | `G-HG9ZJVG0VE` |

## 已完成的埋点

### 机会信号（GOI）
- `sitegen/templates/base.html`：GA4 gtag 脚本（从 `config/site.yaml` 的 `site.analytics.ga_measurement_id` 读取）
- 自动事件：`page_view`、滚动、站内链接等（GA4 增强型衡量）
- 自定义事件：`outbound_click`（点击站外来源链接，携带 `link_url` / `link_text`）
- `sitegen/templates/privacy.html`：隐私说明已更新，注明使用 Google Analytics 与 Cookie

### FormThread
- `index.html`：GA4 gtag 脚本（`G-HG9ZJVG0VE`）；页脚注明使用 Google Analytics
- `src/main.js`：
  - `rfq_open`：点击 CTA / 打开询盘弹窗时触发
  - `generate_lead`：Web3Forms 提交成功后触发（带 `form_name`、`lead_source`、UTM 参数）
  - `outbound_click`：点击站外链接时触发
  - 询盘提交数据新增字段：`utm_source`、`utm_medium`、`utm_campaign`、`utm_term`、`utm_content`、`landing_page`、`referrer`

## 验证结果

- 线上页面已包含 GA4 脚本：GOI、FormThread 均已确认
- 浏览器访问两站后，网络请求均出现 `https://www.google-analytics.com/g/collect`（状态 204），GA4 实时报告显示活跃用户 1

## 待手动完成（需要对应账号）

1. **GA4 关键事件**：正式收到第一条询盘后，进入 FormThread 媒体资源 → 管理 → 数据显示 → 事件，找到 `generate_lead` 并标记为「关键事件」；即可在报告中直接看询盘转化。
2. **Microsoft Clarity**（可选，建议 FormThread）：需要登录 Microsoft 账号，在 clarity.microsoft.com 创建项目后把脚本加入 `index.html`。
3. **Google Search Console 关联**：已分别验证两站并提交 sitemap；可在 GA4 管理 → 产品关联 → Search Console 关联查看自然搜索数据。
4. **Bing Webmaster Tools**：需要登录 Microsoft 账号后添加站点并提交 sitemap。
5. **Cookie 同意**：如 FormThread 面向欧盟访客，建议后续增加简单 Cookie 同意提示或改用无 Cookie 统计方案。

## 每周查看入口

- GA4 实时：媒体资源 → 报告 → 实时
- GA4 获客：「报告 → 获取 → 流量获取」查看来源/渠道
- FormThread 转化：事件 `generate_lead` / `rfq_open`（标记关键事件后可直接看转化率）
- GOI 外链：探索/事件报告筛选 `outbound_click`
- Google Search Console：效果报告查看查询词、页面、国家、CTR、平均排名
