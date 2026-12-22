"""Web 认证：首启设置管理员账密、PBKDF2 哈希、Session 登录态、CSRF 防护。

设计约束：
- 单管理员账号（个人自用系统），凭据哈希存 SQLite settings 表，不落 .env 明文
- 无账号时所有请求重定向到 /setup 完成初始化
- Session 签名密钥从环境变量 GOI_SECRET_KEY 读取，未设置时随机生成（重启后需重新登录）
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets

from starlette.requests import Request
from starlette.responses import RedirectResponse

_ITERATIONS = 260_000


def hash_password(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), _ITERATIONS)
    return f"{salt}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt, expected = stored.split("$", 1)
    except ValueError:
        return False
    candidate = hash_password(password, salt).split("$", 1)[1]
    return hmac.compare_digest(candidate, expected)


def is_configured(repo) -> bool:
    return repo.get_setting("admin_password_hash") is not None


def setup_admin(repo, username: str, password: str):
    repo.set_setting("admin_username", username.strip())
    repo.set_setting("admin_password_hash", hash_password(password))


def check_login(repo, username: str, password: str) -> bool:
    stored_user = repo.get_setting("admin_username") or ""
    stored_hash = repo.get_setting("admin_password_hash") or ""
    return bool(
        stored_hash
        and hmac.compare_digest(username.strip(), stored_user)
        and verify_password(password, stored_hash)
    )


def current_user(request: Request) -> str | None:
    return request.session.get("user")


def login_required(request: Request):
    """路由依赖：未登录跳转登录页，未初始化跳转设置页。"""
    repo = request.app.state.repo
    if not is_configured(repo):
        return RedirectResponse("/setup", status_code=303)
    if not current_user(request):
        return RedirectResponse("/login", status_code=303)
    return None


def make_csrf_token(request: Request) -> str:
    token = request.session.get("csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        request.session["csrf"] = token
    return token


def verify_csrf(request: Request, token: str) -> bool:
    expected = request.session.get("csrf", "")
    return bool(expected) and hmac.compare_digest(expected, token or "")


def session_secret() -> str:
    return os.environ.get("GOI_SECRET_KEY") or secrets.token_urlsafe(32)
