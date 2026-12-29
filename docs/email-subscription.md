# 邮件订阅配置记录（MailerLite 免费版收邮箱 + 手动发送）

> 日期：2026-12-29
> 现状：订阅入口使用 **MailerLite 免费版嵌入表单**（国内直连可用、双重确认、可退订、$0/月）；每日邮件内容仍由 `email-preview` 生成，人工复制到 MailerLite 手动发送。Google 表单（国内受 GFW 影响）与 Beehiiv（嵌入表单被 Cloudflare + PerimeterX 拦截）均已废弃，仅作历史记录保留在文末。

## MailerLite 账号与套餐

- 登录邮箱：`r00t666@petalmail.com`（华为花瓣邮箱；账号密码不写入仓库）
- 账号 ID：`2890942`；品牌/账号名：`GOI`
- 后台：`https://dashboard.mailerlite.com/dashboard`
- 套餐：新账号自带 **14 天高级功能试用**（无需信用卡），到期自动回落到永久 **Free** 计划，不会自动扣费；只有手动升级并填写支付方式后才会收费。
- Free 计划限制（2026-06-16 起生效，截至 2026-12-29 官方说明）：
  - 活跃订阅者上限：**250**
  - 月发送量上限：**2,500 封**（按注册日每月重置）
  - 可同时拥有：3 个自动化、3 个表单、1 个落地页、1 个站点（最多 5 页）、2 个账号席位
  - 超出限额不会自动扣费；表单仍可收集，但发送/新增订阅者会被暂停，需要升级或清理名单
- 官方说明：`https://www.mailerlite.com/help/free-plan-update-faq`、`https://mailerlite.com/help/what-is-included-in-mailerlite-s-14-day-premium-trial`

## 订阅表单

- 表单名（内部）：**机会信号订阅**
- 表单后台：`https://dashboard.mailerlite.com/forms/208149894729303612/overview`
- 表单内部 ID：`208149894729303612`
- 嵌入表单公开 ID：`0lQRS0`
- 订阅者分组：**机会信号订阅者**（Group ID `208149917823141243`）
- 表单文案：
  - 标题：订阅机会信号
  - 副标题：每天精选值得动手的副业、产品与开发机会，直接发到邮箱。
  - 按钮：订阅
  - 成功提示：请查收确认邮件 / 我们已向你的邮箱发送确认邮件，请点击邮件中的链接完成订阅。若未收到，请检查垃圾邮件箱。
- 双重确认（Double opt-in）：**已开启并生效**
  - 发件人：`GOI <newsletter@mail.giay.top>`
  - 发件域名认证：**已完成**（`mail.giay.top`，NameSilo DNS 添加 3 条记录，MailerLite 显示 Authenticated）
  - 说明：MailerLite 2026 起要求发件域名完成 DNS 认证（DKIM + SPF + 验证 TXT）后才能发送双重确认邮件；`r00t666@petalmail.com` 无法认证（不拥有 petalmail.com 的 DNS），因此改用专用子域名 `mail.giay.top`。
  - Free 计划限制：默认确认邮件（主题 `Confirmation email`，英文）**无法在免费计划中编辑**（后台编辑入口返回 403 `Not available on current plan`）；表单提交后的页面成功提示已改为中文。如需中文确认邮件正文，需要升级付费计划，当前 $0 阶段先使用默认模板。
  - NameSilo 的 `giay.top` DNS 已验证记录（TTL 默认；不要影响现有 `goi`/`formthread` CNAME 与 A 记录）：

    | 类型 | Host / Name | Value |
    |---|---|---|
    | CNAME | `litesrv._domainkey.mail` | `litesrv._domainkey.mlsend.com` |
    | TXT | `mail` | `v=spf1 a mx include:_spf.mlsend.com ?all` |
    | TXT | `mail` | `mailerlite-domain-verification=8f287d740bd9e763166711a41011f086b2deb48d` |
- reCAPTCHA：**已关闭**（编辑表单 → Settings → 取消勾选 reCAPTCHA）
  - 原因：MailerLite 表单默认加载 `https://www.google.com/recaptcha/api.js`，国内用户无法访问，会阻断订阅；关闭后导出的嵌入代码不再包含 Google 域名。
- 官方嵌入代码（Universal JS，已写入 `sitegen/templates/subscribe.html`）：

  ```html
  <div class="ml-embedded" data-form="0lQRS0"></div>
  <script>
      (function(w,d,e,u,f,l,n){w[f]=w[f]||function(){(w[f].q=w[f].q||[])
      .push(arguments);},l=d.createElement(e),l.async=1,l.src=u,
      n=d.getElementsByTagName(e)[0],n.parentNode.insertBefore(l,n);})
      (window,document,'script','https://assets.mailerlite.com/js/universal.js','ml');
      ml('account', '2890942');
  </script>
  ```

- 国内可达性验证（2026-12-29，直连不走代理）：
  - `assets.mailerlite.com/js/universal.js` → 200
  - `assets.mailerlite.com/jsonp/.../takel` → 204
  - `groot.mailerlite.com/js/w/webforms.min.js` → 200
  - `assets.mlcdn.com/fonts.css` → 200
  - 表单提交端点：`https://assets.mailerlite.com/jsonp/2890942/forms/208149894729303612/subscribe`
- 站点样式：`sitegen/templates/style.css` 覆盖了 MailerLite 默认灰底/宽度，使用 GOI 纸色与墨线风格，并隐藏表单内部重复标题，仅保留邮箱输入框与订阅按钮。
- 端到端验证（2026-12-29）：
  - 生产页面 `https://goi.giay.top/subscribe/` 正常渲染表单；请求只涉及 `goi.giay.top`、`assets.mailerlite.com`、`groot.mailerlite.com`、`assets.mlcdn.com`、GA/GTM，没有 Google reCAPTCHA 请求。
  - 用测试邮箱 `goi-test-20261229@example.com` 提交表单：JSONP 返回 `{"success":true}`，页面显示中文成功提示，MailerLite 后台出现 Unconfirmed 订阅者并加入分组「机会信号订阅者」，确认邮件统计 `Total emails sent = 1`；验证完成后已删除该测试订阅者。

## GOI 站内改动

- `sitegen/templates/subscribe.html`：替换 Google 表单 iframe 为 MailerLite Universal JS 嵌入；说明双重确认、退订与邮箱由 MailerLite 处理。
- `sitegen/templates/privacy.html`：邮件订阅章节改为说明 MailerLite 收集/保存邮箱、发送确认与退订邮件，并链接 MailerLite 隐私政策。
- `sitegen/templates/style.css`：订阅表单容器与 MailerLite 表单样式覆盖。
- `emailer/digest.py`、`main.py`、`emailer/__init__.py`：用户可见的手动发送说明从 Beehiiv 改为 MailerLite。
- `tests/test_sitegen.py`：断言订阅页包含 `data-form="0lQRS0"` 与 `universal.js`、不包含 Google Forms；隐私页包含 MailerLite。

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
- 不新增 LLM 调用；不调用 MailerLite API；邮件内容复用当天日报已生成的数据。

## 每天手动发送流程（约 1–2 分钟）

1. 打开 `https://goi.giay.top/email/`，点当天日期
2. 登录 MailerLite 后台 → **Campaigns** → **Create campaign** → 选择 **Regular campaign**
3. 收件人选择分组 **机会信号订阅者**
4. 填写邮件主题（复制预览页「邮件主题」）、预览文本（复制「预览文本」），确认发件人为 `GOI <newsletter@mail.giay.top>`
5. 新建邮件内容 → 选择 **Custom HTML**（或粘贴预览页正文；纯文本可用「复制纯文本正文」）
6. 先发送测试邮件到自己的邮箱检查排版与链接，再点击发送
7. 在 MailerLite 后台查看打开率、点击率、退订

## 以后升级触发条件

- 活跃订阅者超过 **250** → Free 上限，需要升级或清理名单
- 每天发信：2,500 封/月 ÷ 30 天 ≈ **83 人/天**；按日更计算，订阅者超过约 80 人就会触及月发送上限
- 或每天手动发送成为负担 → 可升级 MailerLite Comfort（约 $12/月起，按订阅者数浮动）使用自动化/API 发送
- 在此之前保持 $0/月增量成本

## 已废弃方案（仅作历史记录）

### Google 表单（2026-12-28 短期过渡，已废弃）

- 原因：google.com 与 docs.google.com 在国内受 GFW 影响，用户无法稳定访问。
- 编辑 ID：`1XlOSg1ACad3tcmatZ_1hjWIfKD8sW-ER-Hci8DaOg3g`
- 填写链接：`https://docs.google.com/forms/d/e/1FAIpQLSewaDjO9PxNVMcc70lmFUgq_bu_1rBXAcC4aRDhJhvdMo_rPA/viewform`
- 已从 `subscribe.html` 移除；表单回复中 2 条 `example.com` 测试记录可忽略或手动删除。

### Beehiiv（2026-12-28，已废弃）

- Publication：机会信号（ID `41f92059-5103-4f08-afa8-22497568f931`）
- Form ID：`7054a160-1d79-43da-85ab-043e81ffe4f0`
- 废弃原因：嵌入表单提交被 Cloudflare + PerimeterX 拦截，`POST /api/submit` 返回 403 challenge，无任何用户反馈与确认邮件。
