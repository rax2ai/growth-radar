"""采集器韧性测试（V0.2.3 回归）。

覆盖两个线上故障：
1. GitHub 仓库改名 → 301 重定向须跟随；单仓库失败不得清零整个来源
2. 网易 163 邮箱 IMAP 要求登录后发送 ID 命令（RFC 2971），
   否则 SELECT 静默失败、SEARCH 报 "illegal in state AUTH"
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx
import pytest

from collectors.f5bot import F5BotCollector
from collectors.github import GitHubCollector


# ---------- GitHub ----------

def _issue(number=1):
    return {
        "number": number, "title": "t", "body": "b", "labels": [],
        "user": {"login": "u"}, "html_url": "https://x/1",
        "created_at": "2024-01-01T00:00:00Z",
    }


def test_github_follows_rename_redirect_and_isolates_repo_failure(monkeypatch, repo):
    def handler(request):
        path = request.url.path
        if path.endswith("/repos/moved/repo/issues"):
            # 改名仓库：301 到数字 ID 形式（GitHub 的实际行为）
            return httpx.Response(
                301, headers={"location": "https://api.github.com/repositories/123/issues"})
        if path == "/repositories/123/issues":
            return httpx.Response(200, json=[_issue(7)])
        if path.endswith("/repos/bad/repo/issues"):
            return httpx.Response(500, text="boom")
        return httpx.Response(200, json=[_issue(1)])

    transport = httpx.MockTransport(handler)
    real_client = httpx.Client
    monkeypatch.setattr("collectors.github.httpx.Client",
                        lambda **kw: real_client(transport=transport, **kw))

    collector = GitHubCollector(repo, {"repos": ["moved/repo", "bad/repo", "good/repo"]})
    docs = list(collector.fetch())

    external_ids = {d.external_id for d in docs}
    assert "moved/repo#7" in external_ids   # 重定向已跟随
    assert "good/repo#1" in external_ids    # 坏仓库没有拖垮其他仓库
    assert len(docs) == 2


# ---------- F5Bot / IMAP ----------

def _fake_imap(calls, select_ok=True):
    class FakeIMAP:
        def __init__(self, host, port):
            calls.append(("connect", host, port))

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def login(self, user, password):
            calls.append(("login", user))

        def xatom(self, name, *args):
            calls.append(("xatom", name))
            return ("OK", [])

        def select(self, folder):
            calls.append(("select", folder))
            return ("OK", [b"0"]) if select_ok else ("NO", [b"bad folder"])

        def search(self, charset, criteria):
            return ("OK", [b""])

    return FakeIMAP


def test_f5bot_sends_imap_id_before_select(monkeypatch, repo):
    calls = []
    monkeypatch.setattr("collectors.f5bot.imaplib.IMAP4_SSL", _fake_imap(calls))
    monkeypatch.setenv("F5BOT_IMAP_USER", "u@163.com")
    monkeypatch.setenv("F5BOT_IMAP_PASSWORD", "pw")

    collector = F5BotCollector(repo, {"mode": "imap", "imap_host": "imap.163.com"})
    assert list(collector.fetch()) == []

    names = [c[0] for c in calls]
    # ID 必须在 login 之后、select 之前发出（网易强制要求）
    assert names.index("xatom") > names.index("login")
    assert names.index("xatom") < names.index("select")
    assert ("xatom", "ID") in calls


def test_f5bot_select_failure_raises_clear_error(monkeypatch, repo):
    monkeypatch.setattr("collectors.f5bot.imaplib.IMAP4_SSL",
                        _fake_imap([], select_ok=False))
    monkeypatch.setenv("F5BOT_IMAP_USER", "u@163.com")
    monkeypatch.setenv("F5BOT_IMAP_PASSWORD", "pw")

    collector = F5BotCollector(repo, {"mode": "imap", "imap_host": "imap.163.com"})
    with pytest.raises(RuntimeError, match="选择文件夹失败"):
        list(collector.fetch())
