# 公开内容站部署指南（sitegen → GitHub → Pages/Vercel）

目标架构（零新增月成本、零新增运维）：

```
ECS 每周: radar-collect → radar-analyze → sitegen --push
                                              │
                    GitHub 公开仓库（内容即代码）│
                                              ▼
                    Cloudflare Pages / Vercel 自动部署 → 自定义域名 + 自动 HTTPS
```

## 一、创建内容仓库（GitHub，5 分钟）

1. 新建**公开**仓库，如 `growth-radar-site`（无需初始化任何文件）；
2. 生成部署密钥对（在 ECS 上）：
   ```bash
   ssh-keygen -t ed25519 -f ~/.ssh/radar_site_deploy -N "" -C "radar-site-deploy"
   ```
3. 仓库 → Settings → Deploy keys → Add deploy key：粘贴 `~/.ssh/radar_site_deploy.pub`，**勾选 Allow write access**；
4. 首次把仓库克隆为站点工作区：
   ```bash
   cd /opt/goi
   GIT_SSH_COMMAND="ssh -i ~/.ssh/radar_site_deploy" \
     git clone git@github.com:<你的用户名>/growth-radar-site.git sitegen/dist
   ```
   之后 `sitegen --push` 会自动提交推送（dist 即 git 工作区，生成时会保留 .git）。

## 二、托管平台（二选一）

### 方案 A：Cloudflare Pages（推荐，免费档允许商用、不限带宽）

1. dash.cloudflare.com → Workers & Pages → Create → Pages → Connect to Git；
2. 选 `growth-radar-site` 仓库；构建设置：**Framework preset = None，Build command 留空，Output directory = `/`**（站点已是纯静态，无需构建）；
3. 部署完成后得到 `xxx.pages.dev` 临时域名；
4. Custom domains → 添加你的域名：如果域名 DNS 已托管在 Cloudflare，一键自动配置；否则在 DNS 服务商处加 `CNAME @ xxx.pages.dev`（根域名）或 `CNAME radar xxx.pages.dev`（子域名）。

### 方案 B：Vercel

1. vercel.com → Add New → Project → Import `growth-radar-site`；
2. Framework = Other，无需构建命令，Root Directory = `/`；
3. Settings → Domains 添加域名，按提示加 `CNAME cname.vercel-dns.com`；
4. 注意：Vercel Hobby 条款禁止商用，若计划付费订阅请选方案 A 或升级 Pro。

## 三、配置 GOI

1. 「配置」页 → `site`（即 `config/site.yaml`）：
   - `base_url` 改为正式域名（如 `https://radar.yourdomain.com`，结尾不带 `/`）——影响 RSS/sitemap/robots；
   - 站点名称、tagline 按品牌调整；
2. 「环境变量」页无需新增配置。

## 四、订阅表单（Beehiiv 免费档，2500 订阅）

1. 注册 beehiiv.com（免费 Launch 计划）；
2. Audience → Subscribe Forms → 创建表单 → 复制 embed 代码；
3. 粘贴到「配置」页 `site` 的 `subscribe.embed_html`（YAML 多行用 `|` 保持缩进），保存；
4. 重新运行 sitegen 后首页即显示订阅表单；留空则显示 RSS 按钮兜底；
5. 在 Beehiiv 后台开启 double opt-in（合规默认）。

## 五、定时编排

「定时任务」页建议（每周）：

| 顺序 | 任务 | 建议时间 |
|---|---|---|
| 1 | radar-collect | 周六 08:00 |
| 2 | radar-analyze | 周六 09:00 |
| 3 | sitegen | 周六 09:30（Web 触发的 sitegen 不推送；推送用 crontab 跑 `python3 main.py sitegen --push`，或先在 Web 生成、确认内容后手动推送） |

> 推送之所以暂时走 crontab：--push 需要 SSH deploy key 环境，Web 线程里交互式凭据不可用。
> 如希望 Web 定时任务直接推送，确保 goi.service 的运行用户对 `~/.ssh/radar_site_deploy` 可读即可（当前实现使用默认 ssh 配置）。

## 六、验收清单

- [ ] `python3 main.py sitegen` 本地生成成功，dist/index.html 可打开
- [ ] push 后仓库出现提交，Pages/Vercel 状态为 deployed
- [ ] 临时域名可访问首页、/issues/、/repos/...、/rss.xml
- [ ] 自定义域名生效、HTTPS 正常（证书自动签发，约几分钟）
- [ ] `config/site.yaml` 的 base_url 已改为正式域名并重新生成推送
- [ ] 订阅表单提交测试成功，确认邮件到达
- [ ] Google Search Console 提交 sitemap（可选，SEO）
