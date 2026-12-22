"""Web 层端到端测试：初始化 → 登录 → 各页面 → 配置保存 → 触发任务 → 定时配置。"""
import importlib
import os
import sys
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("GOI_DB_PATH", str(tmp_path / "web_test.db"))
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    # web.app 导入时读取环境创建 app；每次测试重建
    for mod in list(sys.modules):
        if mod.startswith(("web", "main")):
            del sys.modules[mod]
    from fastapi.testclient import TestClient
    import web.app as webapp
    importlib.reload(webapp)
    webapp.ENV_PATH = tmp_path / ".env"  # 测试不污染项目根的 .env
    # 配置保存测试不污染项目 config/（否则会在源码树里留下 .bak 副本）
    import shutil
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    for f in (BASE / "config").glob("*.yaml"):
        shutil.copy2(f, cfg_dir / f.name)
    webapp.CONFIG_DIR = cfg_dir
    with TestClient(webapp.app) as c:
        yield c


def _login(client):
    # 首启 → 设置管理员
    resp = client.get("/", follow_redirects=False)
    assert resp.status_code == 303 and resp.headers["location"] == "/setup"
    resp = client.post("/setup", data={"username": "admin", "password": "test-password-123"},
                       follow_redirects=False)
    assert resp.status_code == 303 and resp.headers["location"] == "/"
    return client


def test_setup_and_login_flow(client):
    _login(client)
    resp = client.get("/")
    assert resp.status_code == 200 and "仪表盘" in resp.text

    client.get("/logout")
    resp = client.get("/", follow_redirects=False)
    assert resp.headers["location"] == "/login"

    # 错误密码
    resp = client.post("/login", data={"username": "admin", "password": "wrong-password"})
    assert "用户名或密码错误" in resp.text
    # 正确密码
    resp = client.post("/login", data={"username": "admin", "password": "test-password-123"},
                       follow_redirects=False)
    assert resp.headers["location"] == "/"


def test_pages_require_auth(client):
    _login(client)
    client.get("/logout")
    for path in ["/", "/runs", "/scheduler", "/opportunities", "/documents",
                 "/reports", "/config/sources", "/env"]:
        resp = client.get(path, follow_redirects=False)
        assert resp.status_code == 303 and resp.headers["location"] == "/login", path


def test_config_save_and_validation(client):
    _login(client)
    resp = client.get("/config/scoring")
    assert resp.status_code == 200 and "scoring.yaml" in resp.text
    # 提取 CSRF token
    import re
    token = re.search(r'name="csrf" value="([^"]+)"', resp.text).group(1)

    bad = client.post("/config/scoring", data={"content": "not: [valid", "csrf": token})
    assert "YAML 语法错误" in bad.text

    good_yaml = (BASE / "config" / "scoring.yaml").read_text(encoding="utf-8")
    resp = client.post("/config/scoring", data={"content": good_yaml, "csrf": token},
                       follow_redirects=False)
    assert resp.status_code == 303 and "saved=1" in resp.headers["location"]


def test_scheduler_save(client):
    _login(client)
    resp = client.get("/scheduler")
    import re
    token = re.search(r'name="csrf" value="([^"]+)"', resp.text).group(1)
    resp = client.post("/scheduler/collect", data={
        "csrf": token, "enabled": "on", "mode": "daily", "hour": 6, "minute": 30,
    }, follow_redirects=False)
    assert resp.status_code == 303
    resp = client.get("/scheduler")
    assert "06:30" in resp.text  # 下次运行时间已出现


def test_run_task_and_poll(client):
    _login(client)
    resp = client.get("/runs")
    import re
    token = re.search(r'name="csrf" value="([^"]+)"', resp.text).group(1)
    # 触发一个快速任务（report 无网络依赖）
    resp = client.post("/runs/report", data={"csrf": token}, follow_redirects=False)
    assert resp.status_code == 303
    import time
    time.sleep(2)
    data = client.get("/api/tasks").json()
    assert data["history"] and data["history"][0]["name"] == "report"
    assert data["history"][0]["status"] == "success"


def test_env_page(client):
    _login(client)
    resp = client.get("/env")
    assert resp.status_code == 200
    import re
    token = re.search(r'name="csrf" value="([^"]+)"', resp.text).group(1)
    resp = client.post("/env", data={
        "csrf": token, "LLM_BASE_URL": "https://api.deepseek.com/v1",
        "LLM_API_KEY": "", "LLM_MODEL_MAIN": "deepseek-chat",
        "LLM_MODEL_CHEAP": "", "GITHUB_TOKEN": "", "F5BOT_IMAP_USER": "",
        "F5BOT_IMAP_PASSWORD": "", "GOI_DB_PATH": "", "GOI_SECRET_KEY": "test-secret",
    }, follow_redirects=False)
    assert resp.status_code == 303
    import web.app as webapp
    env_content = webapp.ENV_PATH.read_text(encoding="utf-8")
    assert "LLM_BASE_URL=https://api.deepseek.com/v1" in env_content
    assert "GOI_SECRET_KEY=test-secret" in env_content
