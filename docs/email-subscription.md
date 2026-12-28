# 邮件订阅配置记录（Google Forms 收邮箱 + Beehiiv 手动发送）

> 日期：2026-12-28
> 现状：Beehiiv 自带的嵌入订阅表单位于 Cloudflare + PerimeterX 之后，在当前网络环境提交会返回 403 静默失败（无任何反馈、不发确认邮件），因此订阅入口改用 $0 的 Google 表单收集邮箱；邮件内容仍由 `email-preview` 生成，人工发送时可在 Beehiiv 或 Google 表单回复表中处理。

## Google 表单（当前线上订阅入口）

- 编辑页：`https://docs.google.com/forms/d/1XlOSg1ACad3tcmatZ_1hjWIfKD8sW-ER-Hci8DaOg3g/edit`
- 回复者链接：`https://docs.google.com/forms/d/e/1FAIpQLSewaDjO9PxNVMcc70lmFUgq_bu_1rBXAcC4aRDhJhvdMo_rPA/viewform`
- 嵌入地址：`https://docs.google.com/forms/d/e/1FAIpQLSewaDjO9PxNVMcc70lmFUgq_bu_1rBXAcC4aRDhJhvdMo_rPA/viewform?embedded=true`
- 表单标题：订阅机会信号
- 设置：收集电子邮件地址 = **回复者输入**；向回复者发送回复副本 = **始终**（提交后 Google 表单会向填写邮箱发送回复副本）
- 已发布，知道链接的任何人可填写
- 已进入 `sitegen/templates/subscribe.html` 作为 iframe 嵌入；提交后由 Google 表单自动发送回复副本邮件
- 回复可在 Google 表单「回复」标签查看；可点击「关联到 Google 表格」导出/同步到表格（关联时选择新建电子表格即可）
- 局限：Beehiiv 的订阅列表不会自动同步 Google 表单回复；需要人工将邮箱导入 Beehiiv 后才会进入后续群发。若要真正自动同步到 Beehiiv，需要 Beehiiv API Key（当前账号创建 Key 需完成 Stripe 身份验证）或改用 MailerLite 等有免费表单+双重确认的平台。

## Beehiiv（保留，用于后续发送/迁移）

## Beehiiv 配置

- Publication：**机会信号**（ID `41f92059-5103-4f08-afa8-22497568f931`）
- Publication URL：`https://lees-newsletter-c674c8.beehiiv.com/`（免费版暂未绑定自定义域名）
- 订阅表单：**New subscribe form**
  - Form ID：`7054a160-1d79-43da-85ab-043e81ffe4f0`
  - 标题：订阅机会信号
  - 副标题：每天精选值得动手的副业、产品与开发机会，直接发到邮箱。
  - 双重确认：已开启「Require double opt-in」覆盖
  - 成功提示：订阅成功！请查收确认邮件并点击链接完成订阅。
- 嵌入代码（已加到 `sitegen/templates/subscribe.html`）：
  ```html
  <script async src="https://subscribe-forms.beehiiv.com/v3/loader.js" data-beehiiv-form="7054a160-1d79-43da-85ab-043e81ffe4f0"></script>
  ```
- UTM 归因脚本（已加到订阅页底部）：
  ```html
  <script type="text/javascript" async src="https://subscribe-forms.beehiiv.com/attribution.js"></script>
  ```

## GOI 站内改动

- `sitegen/templates/subscribe.html`：替换“即将上线”占位页，嵌入 Beehiiv 表单；说明双重确认、退订、邮箱由 Beehiiv 处理、不保存邮箱
- `sitegen/templates/privacy.html`：新增「邮件订阅」章节，说明 Beehiiv 处理邮箱与退订，并链接 Beehiiv 隐私政策
- `sitegen/templates/style.css`：订阅表单容器样式
- `sitegen/generator.py`：`robots.txt` 增加 `Disallow: /email/`（邮件预览页不参与搜索收录）

## 每日邮件内容生成（$0 额外成本）

- 模块：`emailer/digest.py`
- 命令：
  ```bash
  python main.py email-preview --date 2026-12-28 --output dist
  ```
  不传 `--date` 时默认使用最新一期；线上 workflow 每日自动执行（sitegen 之后）。
- 规则：从当日 16 条机会中按分数选 6 条——先保证 A–E 每条线最高分 1 条，再补 1 条最高分；输出：
  - `dist/email/<date>/index.html`：预览页（`noindex,nofollow`），含邮件主题、预览文本、一键复制纯文本按钮、渲染后的正文
  - `dist/email/<date>/plain.txt`：主题/预览文本/纯文本正文
  - `dist/email/index.html`：往期邮件预览列表
- 所有站内链接自动带 UTM：`utm_source=newsletter&utm_medium=email&utm_campaign=issue-YYYYMMDD`
- 预览地址：`https://goi.giay.top/email/`；当日预览：`https://goi.giay.top/email/2026-12-28/`
- 不新增 LLM 调用；不调用 Beehiiv API；邮件内容复用了当天日报已经生成好的数据

## 每天手动发送流程（约 1–2 分钟）

1. 打开 `https://goi.giay.top/email/`，点当天日期
2. 在 Beehiiv 后台 → Publish → Posts → New post（或 Newsletter）
3. 复制预览页上的「邮件主题」「预览文本」到对应字段
4. 复制预览页正文（可直接全选邮件正文区域复制富文本；或用“复制纯文本正文”按钮）
5. 确认收件人为全部订阅者，点击发送/发布
6. 在 Beehiiv 后台查看打开率、点击率、退订

## 以后升级触发条件

- 订阅者超过 2,500 → 必须考虑升级 Beehiiv 付费版或迁移到其他平台
- 或每天手动发送成为负担 → 可迁到 MailerLite Comfort（约 $12/月）用 API 自动发送（需要重新走表单/模板，但名单可导出导入）
- 在此之前保持 $0/月增量成本
