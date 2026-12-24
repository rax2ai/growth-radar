"""GOI Web 应用：FastAPI 入口与全部路由。

页面：
- /setup          首次运行：创建管理员账号
- /login /logout  登录登出
- /               仪表盘（统计、最近任务、调度状态）
- /config/{name}  YAML 配置编辑（语法校验 + 自动备份）
- /env            .env 环境变量编辑（LLM/GitHub/F5Bot）
- /runs           手动触发流水线任务 + 实时日志轮询
- /scheduler      定时任务频率设置
- /reports        周报列表与在线查看
- /documents      原始证据浏览
- /opportunities  机会列表 + 人工反馈
"""
from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
import re
import shutil
import sys
from pathlib import Path

import yaml
from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import main as goi_main  # 复用 CLI 的全部业务逻辑

from storage.repository import Repository
from . import auth
from .scheduler import SCHEDULABLE, SchedulerManager
from .tasks import TASKS, registry

log = logging.getLogger("goi.web")

BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG_DIR = BASE_DIR / "config"
REPORTS_DIR = BASE_DIR / "reports"
ENV_PATH = BASE_DIR / ".env"
WEB_DIR = Path(__file__).resolve().parent

CONFIG_FILES = {
    "sources": "sources.yaml",
    "keywords": "keywords.yaml",
    "scoring": "scoring.yaml",
    "budget": "budget.yaml",
    "site": "site.yaml",
}

templates = Jinja2Templates(directory=str(WEB_DIR / "templates"))
templates.env.globals["csrf_token"] = auth.make_csrf_token


def create_app() -> FastAPI:
    goi_main.load_env()
    @asynccontextmanager
    async def lifespan(app_: FastAPI):
        app_.state.scheduler_mgr.start()
        yield
        app_.state.scheduler_mgr.shutdown()

    app = FastAPI(title="副业机会侦察系统", docs_url=None, redoc_url=None, openapi_url=None,
                  lifespan=lifespan)
    app.add_middleware(SessionMiddleware, secret_key=auth.session_secret(),
                       https_only=False, same_site="lax")
    app.mount("/static", StaticFiles(directory=str(WEB_DIR / "static")), name="static")

    app.state.repo = goi_main.get_repo()
    app.state.scheduler_mgr = SchedulerManager(app.state.repo, goi_main)

    def repo() -> Repository:
        return app.state.repo

    def render(request: Request, template: str, **ctx):
        return templates.TemplateResponse(request, template, ctx)

    # ---------- 初始化与登录 ----------

    @app.get("/setup", response_class=HTMLResponse)
    def setup_page(request: Request):
        if auth.is_configured(repo()):
            return RedirectResponse("/", status_code=303)
        return render(request, "setup.html", error=None)

    @app.post("/setup")
    def setup_submit(request: Request, username: str = Form(...), password: str = Form(...)):
        if auth.is_configured(repo()):
            return RedirectResponse("/", status_code=303)
        if len(username.strip()) < 2 or len(password) < 10:
            return render(request, "setup.html",
                          error="用户名至少 2 字符，密码至少 10 位")
        auth.setup_admin(repo(), username, password)
        request.session["user"] = username.strip()
        return RedirectResponse("/", status_code=303)

    @app.get("/login", response_class=HTMLResponse)
    def login_page(request: Request):
        if not auth.is_configured(repo()):
            return RedirectResponse("/setup", status_code=303)
        return render(request, "login.html", error=None)

    @app.post("/login")
    def login_submit(request: Request, username: str = Form(...), password: str = Form(...)):
        if auth.check_login(repo(), username, password):
            request.session["user"] = username.strip()
            return RedirectResponse("/", status_code=303)
        return render(request, "login.html", error="用户名或密码错误")

    @app.get("/logout")
    def logout(request: Request):
        request.session.clear()
        return RedirectResponse("/login", status_code=303)

    # ---------- 仪表盘 ----------

    @app.get("/", response_class=HTMLResponse)
    def dashboard(request: Request):
        guard = auth.login_required(request)
        if guard:
            return guard
        r = repo()
        return render(
            request, "dashboard.html",
            stats=r.stats(),
            recent_jobs=r.recent_jobs(10),
            next_runs=app.state.scheduler_mgr.next_runs(),
            schedulable=SCHEDULABLE,
            llm_mode=bool(os.environ.get("LLM_API_KEY", "").strip()),
            running_tasks=registry.status()["running"],
        )

    # ---------- 配置管理 ----------

    @app.get("/config/{name}", response_class=HTMLResponse)
    def config_page(request: Request, name: str, saved: bool = False, error: str = ""):
        guard = auth.login_required(request)
        if guard:
            return guard
        if name not in CONFIG_FILES:
            return RedirectResponse("/", status_code=303)
        content = (CONFIG_DIR / CONFIG_FILES[name]).read_text(encoding="utf-8")
        return render(request, "config.html", name=name, filename=CONFIG_FILES[name],
                      content=content, saved=saved, error=error)

    @app.post("/config/{name}")
    def config_save(request: Request, name: str, content: str = Form(...),
                    csrf: str = Form(...)):
        guard = auth.login_required(request)
        if guard:
            return guard
        if name not in CONFIG_FILES or not auth.verify_csrf(request, csrf):
            return RedirectResponse("/", status_code=303)
        try:
            yaml.safe_load(content)
        except yaml.YAMLError as exc:
            return render(request, "config.html", name=name, filename=CONFIG_FILES[name],
                          content=content, saved=False, error=f"YAML 语法错误：{exc}")
        target = CONFIG_DIR / CONFIG_FILES[name]
        shutil.copy2(target, str(target) + ".bak")  # 保存前自动备份
        target.write_text(content, encoding="utf-8")
        return RedirectResponse(f"/config/{name}?saved=1", status_code=303)

    # ---------- .env 管理 ----------

    ENV_KEYS = ["LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL_MAIN", "LLM_MODEL_CHEAP",
                "GITHUB_TOKEN", "F5BOT_IMAP_USER", "F5BOT_IMAP_PASSWORD",
                "GOI_DB_PATH", "GOI_SECRET_KEY"]

    def read_env() -> dict:
        values = {k: "" for k in ENV_KEYS}
        if ENV_PATH.is_file():
            for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
                if "=" in line and not line.strip().startswith("#"):
                    key, _, value = line.partition("=")
                    if key.strip() in values:
                        values[key.strip()] = value.strip()
        return values

    @app.get("/env", response_class=HTMLResponse)
    def env_page(request: Request, saved: bool = False):
        guard = auth.login_required(request)
        if guard:
            return guard
        return render(request, "env.html", values=read_env(), saved=saved)

    @app.post("/env")
    async def env_save(request: Request):
        guard = auth.login_required(request)
        if guard:
            return guard
        form = await request.form()
        if not auth.verify_csrf(request, str(form.get("csrf", ""))):
            return RedirectResponse("/", status_code=303)
        existing = read_env()
        # 从表单取值并立即对当前进程生效（新进程启动时仍会读 .env）
        lines = []
        for key in ENV_KEYS:
            value = str(form.get(key, existing.get(key, "")) or "").strip()
            lines.append(f"{key}={value}")
            if value:
                os.environ[key] = value
            else:
                os.environ.pop(key, None)
        ENV_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return RedirectResponse("/env?saved=1", status_code=303)

    # ---------- 手动运行 ----------

    @app.get("/runs", response_class=HTMLResponse)
    def runs_page(request: Request):
        guard = auth.login_required(request)
        if guard:
            return guard
        return render(request, "runs.html", tasks=TASKS, status=registry.status())

    @app.post("/runs/{task}")
    def run_task(request: Request, task: str, csrf: str = Form(...)):
        guard = auth.login_required(request)
        if guard:
            return guard
        if not auth.verify_csrf(request, csrf):
            return RedirectResponse("/runs", status_code=303)
        ok, msg = registry.start(task, goi_main)
        log.info("Web 触发任务 %s：%s", task, msg)
        return RedirectResponse("/runs", status_code=303)

    @app.get("/api/tasks")
    def tasks_api(request: Request):
        guard = auth.login_required(request)
        if guard:
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        return registry.status()

    # ---------- 定时任务 ----------

    @app.get("/scheduler", response_class=HTMLResponse)
    def scheduler_page(request: Request, saved: bool = False):
        guard = auth.login_required(request)
        if guard:
            return guard
        mgr = app.state.scheduler_mgr
        return render(request, "scheduler.html",
                      schedulable=SCHEDULABLE,
                      configs=mgr.load_configs(),
                      next_runs=mgr.next_runs(),
                      saved=saved)

    @app.post("/scheduler/{name}")
    def scheduler_save(request: Request, name: str, csrf: str = Form(...),
                       enabled: str = Form("off"), mode: str = Form("daily"),
                       every_hours: int = Form(24), day_of_week: int = Form(5),
                       hour: int = Form(7), minute: int = Form(0)):
        guard = auth.login_required(request)
        if guard:
            return guard
        if name not in SCHEDULABLE or not auth.verify_csrf(request, csrf):
            return RedirectResponse("/", status_code=303)
        app.state.scheduler_mgr.save_config(name, {
            "enabled": enabled == "on",
            "mode": mode if mode in ("interval", "daily", "weekly") else "daily",
            "every_hours": max(min(every_hours, 168), 1),
            "day_of_week": max(min(day_of_week, 6), 0),
            "hour": max(min(hour, 23), 0),
            "minute": max(min(minute, 59), 0),
        })
        return RedirectResponse("/scheduler?saved=1", status_code=303)

    # ---------- 报告 ----------

    @app.get("/reports", response_class=HTMLResponse)
    def reports_page(request: Request):
        guard = auth.login_required(request)
        if guard:
            return guard
        files = sorted(REPORTS_DIR.glob("*.md"), reverse=True) if REPORTS_DIR.is_dir() else []
        return render(request, "reports.html",
                      files=[{"name": f.name, "mtime": f.stat().st_mtime,
                              "size": f.stat().st_size} for f in files])

    @app.get("/reports/{filename}", response_class=HTMLResponse)
    def report_view(request: Request, filename: str):
        guard = auth.login_required(request)
        if guard:
            return guard
        if not re.fullmatch(r"[\w.\-]+\.md", filename):
            return RedirectResponse("/reports", status_code=303)
        path = REPORTS_DIR / filename
        if not path.is_file():
            return RedirectResponse("/reports", status_code=303)
        try:
            import markdown
            html_body = markdown.markdown(path.read_text(encoding="utf-8"),
                                          extensions=["tables", "fenced_code"])
        except ImportError:
            html_body = f"<pre>{path.read_text(encoding='utf-8')}</pre>"
        return render(request, "report_view.html", filename=filename, html_body=html_body)

    # ---------- 数据浏览 ----------

    @app.get("/documents", response_class=HTMLResponse)
    def documents_page(request: Request, source: str = ""):
        guard = auth.login_required(request)
        if guard:
            return guard
        return render(request, "documents.html",
                      documents=repo().recent_documents(100, source or None),
                      source=source)

    @app.get("/opportunities", response_class=HTMLResponse)
    def opportunities_page(request: Request):
        guard = auth.login_required(request)
        if guard:
            return guard
        r = repo()
        evaluations = r.latest_evaluations()
        items = []
        for opp in r.list_opportunities():
            ev = evaluations.get(opp["id"])
            items.append({"opp": opp, "ev": ev,
                          "evidence": r.opportunity_evidence(opp["id"])[:4]})
        return render(request, "opportunities.html", items=items)

    @app.get("/radar", response_class=HTMLResponse)
    def radar_page(request: Request, week: str = "", excluded: str = ""):
        guard = auth.login_required(request)
        if guard:
            return guard
        r = repo()
        return render(request, "radar.html",
                      insights=r.radar_insights(week=week or None, limit=50),
                      board=r.radar_growth_board()[:50],
                      exclusions=r.list_radar_exclusions(),
                      week=week,
                      excluded_notice=excluded)

    @app.post("/radar/exclude")
    def radar_exclude(request: Request, repo_name: str = Form(...),
                      reason: str = Form(""), csrf: str = Form(...)):
        guard = auth.login_required(request)
        if guard:
            return guard
        if not auth.verify_csrf(request, csrf):
            return RedirectResponse("/radar", status_code=303)
        repo().add_radar_exclusion(repo_name.strip(), reason.strip())
        return RedirectResponse("/radar", status_code=303)

    @app.post("/radar/exclude-batch")
    async def radar_exclude_batch(request: Request):
        guard = auth.login_required(request)
        if guard:
            return guard
        form = await request.form()  # 手动解析：同名多值字段 repo_names 用 getlist 取
        if not auth.verify_csrf(request, str(form.get("csrf", ""))):
            return RedirectResponse("/radar", status_code=303)
        names = [str(v) for v in form.getlist("repo_names")]
        if names:
            n = repo().add_radar_exclusions(names, str(form.get("reason", "")).strip())
            log.info("批量剔除 %d 个仓库", n)
        return RedirectResponse("/radar", status_code=303)

    @app.post("/radar/include")
    def radar_include(request: Request, repo_name: str = Form(...),
                      csrf: str = Form(...)):
        guard = auth.login_required(request)
        if guard:
            return guard
        if not auth.verify_csrf(request, csrf):
            return RedirectResponse("/radar", status_code=303)
        repo().remove_radar_exclusion(repo_name.strip())
        return RedirectResponse("/radar", status_code=303)

    @app.post("/opportunities/{opp_id}/feedback")
    def opportunity_feedback(request: Request, opp_id: int, decision: str = Form(...),
                             reason: str = Form(""), csrf: str = Form(...)):
        guard = auth.login_required(request)
        if guard:
            return guard
        if not auth.verify_csrf(request, csrf) or decision not in (
                "valuable", "worthless", "duplicate", "watch"):
            return RedirectResponse("/opportunities", status_code=303)
        r = repo()
        r.insert_feedback("opportunity", opp_id, decision, reason)
        if decision in ("worthless", "duplicate"):
            r.conn.execute("UPDATE opportunities SET status = ? WHERE id = ?",
                           ("rejected" if decision == "worthless" else "duplicate", opp_id))
            r.conn.commit()
        return RedirectResponse("/opportunities", status_code=303)

    return app


app = create_app()
