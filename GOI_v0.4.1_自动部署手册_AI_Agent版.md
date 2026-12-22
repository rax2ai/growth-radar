# GOI v0.4.1 自动部署手册（AI Agent 执行版）

> **本文档的读者是 AI Agent**（在人类监督下执行）。
> 执行规则：
> 1. 严格按章节顺序执行；每步含「执行」「验证」「失败处理」三部分，验证通过才能进入下一步；
> 2. 所有命令以 bash 编写。若运行环境是 Windows PowerShell，先读附录 A 的语法差异表再执行；
> 3. 遇到需要人工的动作（§0.2 的三件事），停下来明确请求人类完成后再继续；
> 4. 任何命令返回非零退出码且「失败处理」无对应条目时，停止执行并报告，不要自行发挥；
> 5. 不得将任何密钥打印到日志、提交进仓库、或写入 §0.1 以外的文件。

---

## 0. 变量表与人工准备

### 0.1 变量表（执行前由人类填写，Agent 全程引用，不要硬编码）

```bash
# ---- GitHub ----
export GH_USER=""                 # GitHub 用户名
export REPO_NAME="growth-radar"   # 内容仓库名（不存在则创建）
export GH_TOKEN=""                # GitHub Personal Access Token（workflow + repo 权限）

# ---- LLM（OpenAI 兼容协议）----
export LLM_API_KEY=""             # 例：sk-xxx（DeepSeek 或其他）
export LLM_BASE_URL="https://api.deepseek.com/v1"
export LLM_MODEL_MAIN="deepseek-chat"

# ---- Cloudflare ----
export CF_API_TOKEN=""            # Cloudflare API Token（权限见 §0.2-B）
export CF_ACCOUNT_ID=""           # Cloudflare 账户 ID（dash 右侧栏可见）
export CF_ZONE_ID=""              # 域名的 Zone ID（域名 Overview 页右下角）
export SITE_DOMAIN="radar.example.com"   # 站点最终域名（子域名形式）
export PAGES_PROJECT="growth-radar"      # Cloudflare Pages 项目名（小写字母数字连字符）

# ---- 本地路径 ----
export GOI_SRC=""                 # goi_v0.4.1.zip 解压后的目录（含 main.py）
```

### 0.2 必须由人工一次性完成的三件事

**A. GitHub Token**：https://github.com/settings/personal-access-tokens/new 创建
Fine-grained token，Repository access 选 Only select repositories（如果仓库已存在）
或 All repositories，Permissions 勾选 Contents: Read and write、Workflows: Read and write、
Secrets: Read and write、Variables: Read and write。填入 `GH_TOKEN`。
（也可以执行 `gh auth login` 交互登录代替 token，二选一。）

**B. Cloudflare API Token**：dash.cloudflare.com → 右上角头像 → My Profile →
API Tokens → Create Token → 用 "Edit Cloudflare Workers" 模板，再补充权限：
Account / Cloudflare Pages / Edit；Zone / DNS / Edit。Account Resources 选本账户，
Zone Resources 选目标域名。填入 `CF_API_TOKEN`。
`CF_ACCOUNT_ID` 与 `CF_ZONE_ID` 在 dash.cloudflare.com 点进域名后右侧栏复制。

**C.（可选，可延后）Beehiiv 订阅表单**：注册 beehiiv.com → Audience →
Subscribe Forms → 创建表单 → 复制 embed HTML。没有它网站也能上线
（首页自动显示 RSS 订阅按钮），上线后再补。拿到后交给 Agent 执行 §9。

### 0.3 环境自检（Agent 第一步必须执行）

```bash
# 需要：git、gh（GitHub CLI）、python3.11+、pip、node/npx（wrangler 用）、curl、unzip
for cmd in git gh python3 pip3 npx curl unzip; do
  command -v $cmd >/dev/null || echo "MISSING: $cmd"
done
python3 --version   # 需 >= 3.11
echo "GH_TOKEN=${GH_TOKEN:+SET}" # 应输出 SET，不应泄露内容
```

**失败处理**：缺 `gh` → https://cli.github.com 安装；缺 node → https://nodejs.org；
缺 Python → 先装再续。密钥未设置 → 请求人类填写 §0.1。

---

## 1. 创建 GitHub 仓库并上传代码

**执行**：

```bash
export GH_TOKEN=$GH_TOKEN   # gh CLI 会读取该环境变量
cd "$GOI_SRC"

# 创建公开仓库（已存在则跳过报错即可）
gh repo create "$REPO_NAME" --public --confirm 2>/dev/null || echo "repo exists, continue"

# 初始化并推送（.gitignore 已排除 .env、data/goi.db，不会泄密）
[ -d .git ] || git init
git add -A
git commit -m "goi v0.4.1" 2>/dev/null || echo "nothing to commit"
git branch -M main
git remote get-url origin 2>/dev/null || \
  git remote add origin "https://github.com/${GH_USER}/${REPO_NAME}.git"
git push -u origin main
```

**验证**：

```bash
gh repo view "${GH_USER}/${REPO_NAME}" --json visibility --jq .visibility
# 期望输出: PUBLIC
curl -s "https://api.github.com/repos/${GH_USER}/${REPO_NAME}/contents/main.py" | head -c 80
# 期望: 返回 JSON（文件存在）
```

**失败处理**：push 认证失败 → 检查 GH_TOKEN 权限是否含 Contents 写；
`gh repo create` 报名称已存在且不是自己的 → 改 `REPO_NAME`。

---

## 2. 写入 Actions 工作流（含 Cloudflare Pages 部署）

**说明**：与包内 `deploy/github_actions/weekly_radar.yml` 相比，此版本在最后
增加了 wrangler 直接部署步骤——这样 Cloudflare Pages 无需在网页端"Connect to Git"，
整个流程 100% 可自动化。

**执行**：

```bash
cd "$GOI_SRC"
mkdir -p .github/workflows
cat > .github/workflows/weekly_radar.yml <<'WORKFLOW_EOF'
name: weekly-radar

on:
  schedule:
    - cron: '0 1 * * 6'    # 每周六 UTC 01:00（北京 09:00）
  workflow_dispatch: {}    # 支持页面/CLI 手动触发

permissions:
  contents: write

concurrency:
  group: weekly-radar

jobs:
  radar:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4

      - uses: actions/setup-python@v5
        with:
          python-version: '3.12'
          cache: pip

      - name: Install dependencies
        run: pip install -r requirements.txt

      - name: Radar pipeline (collect -> analyze -> sitegen)
        env:
          GOI_DB_PATH: data/radar.db
          GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
          LLM_API_KEY: ${{ secrets.LLM_API_KEY }}
          LLM_BASE_URL: ${{ vars.LLM_BASE_URL }}
          LLM_MODEL_MAIN: ${{ vars.LLM_MODEL_MAIN }}
        run: |
          python main.py radar-collect
          python main.py radar-analyze
          python main.py sitegen --output dist

      - name: Commit site and radar DB
        run: |
          git config user.name "radar-bot"
          git config user.email "radar-bot@users.noreply.github.com"
          git add dist data/radar.db
          git diff --cached --quiet && echo "no changes" || \
            git commit -m "weekly radar $(date -u +'%Y-%m-%d')"
          git push

      - name: Deploy to Cloudflare Pages
        env:
          CLOUDFLARE_API_TOKEN: ${{ secrets.CF_API_TOKEN }}
          CLOUDFLARE_ACCOUNT_ID: ${{ vars.CF_ACCOUNT_ID }}
        run: npx wrangler@3 pages deploy dist --project-name "$PAGES_PROJECT" --commit-dirty=true
WORKFLOW_EOF
# 把项目名注入（workflow 不支持在 run 里读 vars 赋给 shell 变量的简洁写法，直接写死更稳）
sed -i "s/\"\$PAGES_PROJECT\"/\"${PAGES_PROJECT}\"/" .github/workflows/weekly_radar.yml
git add .github/workflows/weekly_radar.yml
git commit -m "add weekly radar workflow"
git push
```

**验证**：

```bash
gh workflow list
# 期望输出含: weekly-radar
python3 -c "import yaml,sys; yaml.safe_load(open('.github/workflows/weekly_radar.yml'))" && echo "YAML OK"
```

**失败处理**：sed 在 macOS 上需 `sed -i ''`；Windows 无 sed → 用编辑器或 Python 替换。

---

## 3. 配置 Secrets 与 Variables

**执行**：

```bash
cd "$GOI_SRC"
gh secret set LLM_API_KEY --body "$LLM_API_KEY"
gh secret set CF_API_TOKEN --body "$CF_API_TOKEN"
gh variable set LLM_BASE_URL --body "$LLM_BASE_URL"
gh variable set LLM_MODEL_MAIN --body "$LLM_MODEL_MAIN"
gh variable set CF_ACCOUNT_ID --body "$CF_ACCOUNT_ID"
```

**验证**：

```bash
gh secret list    # 期望含 LLM_API_KEY、CF_API_TOKEN（值不可见，正常）
gh variable list  # 期望含 LLM_BASE_URL、LLM_MODEL_MAIN、CF_ACCOUNT_ID
```

**失败处理**：报权限不足 → GH_TOKEN 需要 Secrets/Variables 读写权限，或改用
`gh auth login` 交互登录后重试。

---

## 4. 初始化雷达数据库并提交

**执行**：

```bash
cd "$GOI_SRC"
pip3 install -r requirements.txt
mkdir -p data
# Linux/macOS:
GOI_DB_PATH=data/radar.db python3 main.py init-db
# Windows PowerShell 见附录 A
git add data/radar.db
git commit -m "init radar db"
git push
```

**验证**：

```bash
python3 -c "
import sqlite3
c = sqlite3.connect('data/radar.db')
t = [r[0] for r in c.execute(\"SELECT name FROM sqlite_master WHERE type='table'\")]
assert 'gh_radar_snapshots' in t and 'gh_radar_exclusions' in t, t
print('DB OK:', [x for x in t if x.startswith('gh_')])"
```

---

## 5. 创建 Cloudflare Pages 项目

**执行**：

```bash
export CLOUDFLARE_API_TOKEN=$CF_API_TOKEN
export CLOUDFLARE_ACCOUNT_ID=$CF_ACCOUNT_ID
cd "$GOI_SRC"
npx wrangler@3 pages project create "$PAGES_PROJECT" --production-branch main
```

**验证**：

```bash
curl -s -H "Authorization: Bearer $CF_API_TOKEN" \
  "https://api.cloudflare.com/client/v4/accounts/$CF_ACCOUNT_ID/pages/projects/$PAGES_PROJECT" \
  | python3 -c "import json,sys; d=json.load(sys.stdin); print('OK:', d['result']['name'], d['result']['subdomain'])"
# 期望输出 OK: growth-radar growth-radar.pages.dev（记下 subdomain 备用）
```

**失败处理**：项目名冲突 → 改 `PAGES_PROJECT` 并同步修改 §2 生成的 workflow 里的
`--project-name`；401 → 检查 CF_API_TOKEN 权限是否含 Pages Edit。

---

## 6. 触发首次运行（关键验证点）

**执行**：

```bash
cd "$GOI_SRC"
gh workflow run weekly-radar.yml
sleep 15
gh run list --workflow=weekly-radar.yml --limit 1
# 监控直到结束（status 从 in_progress 变为 completed）：
RUN_ID=$(gh run list --workflow=weekly-radar.yml --limit 1 --json databaseId --jq '.[0].databaseId')
gh run watch "$RUN_ID" --exit-status && echo "RUN OK" || echo "RUN FAILED"
```

**验证**：

```bash
# 1) 仓库出现自动提交
git pull -q && git log --oneline -2
# 期望含: weekly radar <日期>

# 2) dist 已生成
ls dist/index.html dist/rss.xml dist/sitemap.xml

# 3) 线上可访问（部署可能有 1~2 分钟延迟，必要时重试）
for i in 1 2 3 4 5; do
  CODE=$(curl -s -o /dev/null -w "%{http_code}" "https://${PAGES_PROJECT}.pages.dev/")
  [ "$CODE" = "200" ] && echo "SITE OK" && break || sleep 30
done

# 4) 雷达库有数据
python3 -c "
import sqlite3
c = sqlite3.connect('data/radar.db')
n = c.execute('SELECT COUNT(*) FROM gh_radar_snapshots').fetchone()[0]
assert n > 100, f'快照过少: {n}'
print(f'快照 OK: {n} 条')"
```

**预期现象（非故障）**：首次运行 `radar-analyze` 候选为 0（增速需跨周快照，
第二周起正常）；首页"首周入榜"标记。

**失败处理**：
- `gh run view "$RUN_ID" --log-failed` 查看失败步骤日志；
- Search API 403：下轮自动恢复，不影响验证主流程；
- LLM 401：检查 §3 的 LLM_API_KEY / LLM_BASE_URL；
- wrangler 部署 401：检查 CF_API_TOKEN 的 Pages Edit 权限与 CF_ACCOUNT_ID。

---

## 7. 绑定自定义域名

**执行**（域名 DNS 已托管在 Cloudflare 时）：

```bash
# 1) Pages 项目添加自定义域名
curl -s -X POST -H "Authorization: Bearer $CF_API_TOKEN" \
  -H "Content-Type: application/json" \
  "https://api.cloudflare.com/client/v4/accounts/$CF_ACCOUNT_ID/pages/projects/$PAGES_PROJECT/domains" \
  -d "{\"name\":\"$SITE_DOMAIN\"}"

# 2) 添加 CNAME 记录（radar → pages.dev，开启 CDN 代理）
SUB="${SITE_DOMAIN%%.*}"
curl -s -X POST -H "Authorization: Bearer $CF_API_TOKEN" \
  -H "Content-Type: application/json" \
  "https://api.cloudflare.com/client/v4/zones/$CF_ZONE_ID/dns_records" \
  -d "{\"type\":\"CNAME\",\"name\":\"$SUB\",\"content\":\"${PAGES_PROJECT}.pages.dev\",\"proxied\":true}"
```

**验证**（证书签发需 1~15 分钟，轮询）：

```bash
for i in $(seq 1 20); do
  CODE=$(curl -s -o /dev/null -w "%{http_code}" "https://$SITE_DOMAIN/")
  [ "$CODE" = "200" ] && echo "DOMAIN OK" && break || sleep 60
done
```

**失败处理**：Pages domains API 返回已存在 → 忽略继续；超过 20 分钟未生效 →
检查 DNS 记录是否 proxied=true、域名 NS 是否确实指向 Cloudflare。

---

## 8. 更新站点正式域名并重新生成

**执行**：

```bash
cd "$GOI_SRC"
python3 - <<'PYEOF'
import os, re
p = "config/site.yaml"
s = open(p, encoding="utf-8").read()
s = re.sub(r'base_url: ".*?"', f'base_url: "https://{os.environ["SITE_DOMAIN"]}"', s, count=1)
open(p, "w", encoding="utf-8").write(s)
print(open(p, encoding="utf-8").read())
PYEOF
git add config/site.yaml && git commit -m "set base_url" && git push
gh workflow run weekly-radar.yml
sleep 15
RUN_ID=$(gh run list --workflow=weekly-radar.yml --limit 1 --json databaseId --jq '.[0].databaseId')
gh run watch "$RUN_ID" --exit-status
```

**验证**：

```bash
curl -s "https://$SITE_DOMAIN/sitemap.xml" | head -5
# 期望: URL 均为 https://$SITE_DOMAIN/...
curl -s "https://$SITE_DOMAIN/rss.xml" | grep -o "<link>[^<]*" | head -2
```

---

## 9.（可选）接入 Beehiiv 订阅表单

**前置**：人类已完成 §0.2-C，把 embed HTML 交给 Agent（存为 `$BEEHIIV_EMBED_FILE`）。

**执行**：

```bash
cd "$GOI_SRC"
python3 - <<'PYEOF'
import os
embed = open(os.environ["BEEHIIV_EMBED_FILE"], encoding="utf-8").read().strip()
indented = "\n".join("    " + line for line in embed.splitlines())
p = "config/site.yaml"
s = open(p, encoding="utf-8").read()
s = s.replace('embed_html: ""', 'embed_html: |\n' + indented)
open(p, "w", encoding="utf-8").write(s)
print("embed written")
PYEOF
git add config/site.yaml && git commit -m "add subscribe form" && git push
gh workflow run weekly-radar.yml
```

**验证**：下次部署完成后 `curl -s "https://$SITE_DOMAIN/" | grep -i beehiiv` 有输出；
并在 Beehiiv 后台开启 double opt-in，用测试邮箱完成一次订阅确认。

---

## 10. 最终验收清单（全部命令化）

```bash
# 1. 工作流状态
gh run list --workflow=weekly-radar.yml --limit 1 --json conclusion --jq '.[0].conclusion'
# 期望: success

# 2. 页面可访问性
for path in "/" "/issues/" "/topics/" "/reviews/" "/about/" "/privacy/" "/rss.xml" "/sitemap.xml" "/robots.txt"; do
  CODE=$(curl -s -o /dev/null -w "%{http_code}" "https://$SITE_DOMAIN$path")
  echo "$path -> $CODE"   # 全部期望 200
done

# 3. 至少一个项目页存在
curl -s "https://$SITE_DOMAIN/sitemap.xml" | grep -o "https://[^<]*/repos/[^<]*" | head -1 | \
  xargs -I{} curl -s -o /dev/null -w "repo page -> %{http_code}\n" {}

# 4. 无密钥泄漏
git log --all -p | grep -iE "sk-[a-z0-9]{20}|api_key.*=.*[a-z0-9]{20}" | head -3
# 期望: 无输出
```

全部通过后，向人类报告：**站点已上线，第二周（下次定时运行后）将出现带增速排序的完整榜单和 LLM 分析。**

---

## 11. 运维速查（上线后）

```bash
# 手动触发一期
gh workflow run weekly-radar.yml

# 剔除项目（在任何有 Python 的机器，clone 仓库后执行）
GOI_DB_PATH=data/radar.db python3 main.py radar-exclude torvalds/linux --reason "无参考价值"
git add data/radar.db && git commit -m exclude && git push

# 调整分析数量/阈值：编辑 config/sources.yaml 的 github_radar 段，提交即生效
# LLM 预算上限：config/budget.yaml 的 monthly_limit_usd

# 查看最近一次运行日志
gh run view --log --job=$(gh run list --workflow=weekly-radar.yml --limit 1 --json databaseId --jq '.[0].databaseId')
```

---

## 附录 A：Windows PowerShell 语法差异

| 操作 | bash | PowerShell |
|---|---|---|
| 设环境变量 | `export X=1` | `$env:X="1"` |
| 前缀式环境变量 | `GOI_DB_PATH=data/radar.db python3 main.py init-db` | `$env:GOI_DB_PATH="data/radar.db"; python main.py init-db` |
| python | `python3` | `python` 或 `py` |
| sed -i | `sed -i "s/a/b/" f` | `(Get-Content f) -replace 'a','b' \| Set-Content f` |
| heredoc | `cat > f <<'EOF' ... EOF` | `@' ... '@ \| Set-Content f -Encoding utf8` |
| seq 循环 | `for i in $(seq 1 20)` | `1..20 \| ForEach-Object` |
| xargs | `xargs -I{} cmd {}` | `ForEach-Object { cmd $_ }` |

## 附录 B：故障排查速查表

| 现象 | 处理 |
|---|---|
| 首周无分析、无增速 | 正常，跨周差分需第二次运行 |
| Search API 403 rate limit | 下轮自动恢复；持续出现则调小 sources.yaml 的 per_bucket_limit |
| 预算耗尽停止分析 | 调 budget.yaml 的 monthly_limit_usd，或等下月自动恢复 |
| Pages 项目名已存在 | 改 PAGES_PROJECT 并同步 workflow 里的 --project-name |
| 自定义域名 15 分钟未生效 | 查 DNS 记录 proxied=true；域名 NS 须在 Cloudflare |
| workflow push 冲突 | 人工 git pull --rebase 解决 data/radar.db 冲突后重触发 |
| wrangler 报 authentication error | CF_API_TOKEN 缺 Pages Edit 权限，回 §0.2-B 重建 |
