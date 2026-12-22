"""F5Bot 告警邮件采集器。

F5Bot（https://f5bot.com/）在 Reddit / HN 出现关键词时发邮件告警。
两种接入模式：
- imap：定时拉取告警邮箱（账号密码走环境变量，不落盘）
- eml_dir：离线导入 .eml 文件（测试 / 手动导出场景）

解析策略是容错式的：从正文中提取 URL 与其上下文行作为证据片段，
不依赖 F5Bot 邮件版式的稳定性。
"""
from __future__ import annotations

import email
import imaplib
import logging
import os
import re
from email.message import Message
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Iterable

from pipeline.normalize import normalize_text
from storage.models import RawDocument

from .base import BaseCollector

log = logging.getLogger("goi.collectors.f5bot")

_URL_RE = re.compile(r"https?://[^\s<>\"')\]]+")


def _plain_body(msg: Message) -> str:
    """取 text/plain 正文；没有则退化为 text/html 清洗结果。"""
    plain, html_part = "", ""
    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            if ctype == "text/plain":
                plain += part.get_payload(decode=True).decode(
                    part.get_content_charset() or "utf-8", errors="replace"
                )
            elif ctype == "text/html":
                html_part += part.get_payload(decode=True).decode(
                    part.get_content_charset() or "utf-8", errors="replace"
                )
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            plain = payload.decode(msg.get_content_charset() or "utf-8", errors="replace")
    return plain or normalize_text(html_part)


def parse_alert_email(msg: Message, source_name: str = "f5bot") -> list[RawDocument]:
    """把一封 F5Bot 告警邮件解析为若干 RawDocument（每个命中 URL 一条）。"""
    subject = msg.get("Subject", "")
    body = _plain_body(msg)
    try:
        published = parsedate_to_datetime(msg.get("Date")).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        published = None

    lines = [ln.strip() for ln in body.splitlines()]
    docs: list[RawDocument] = []
    seen: set[str] = set()
    for i, line in enumerate(lines):
        for url in _URL_RE.findall(line):
            url = url.rstrip(".,;")
            if "f5bot.com" in url or url in seen:
                continue
            seen.add(url)
            # 上下文：URL 所在行 + 前一行（通常是标题），凑成证据片段
            context_lines = [ln for ln in (lines[i - 1] if i > 0 else "", line) if ln]
            snippet = normalize_text("\n".join(context_lines))
            title = lines[i - 1][:200] if i > 0 and lines[i - 1] else url
            docs.append(
                RawDocument(
                    source=source_name,
                    external_id=f"{msg.get('Message-ID', '')}#{len(docs)}",
                    url=url,
                    title=title,
                    content=snippet,
                    published_at=published,
                    ingestion_method="email_alert",
                    raw_json=subject,
                )
            )
    return docs


class F5BotCollector(BaseCollector):
    name = "f5bot"

    def _iter_messages_imap(self) -> Iterable[Message]:
        host = self.config.get("imap_host", "")
        user = os.environ.get("F5BOT_IMAP_USER", "")
        password = os.environ.get("F5BOT_IMAP_PASSWORD", "")
        if not (host and user and password):
            raise RuntimeError("F5Bot IMAP 未配置：检查 sources.yaml 与环境变量")
        folder = self.config.get("imap_folder", "INBOX")
        sender_filter = self.config.get("sender_filter", "f5bot")
        with imaplib.IMAP4_SSL(host, int(self.config.get("imap_port", 993))) as imap:
            imap.login(user, password)
            # 网易系（163/126/yeah）等国内邮箱强制要求 IMAP ID（RFC 2971）：
            # 不发 ID 时 SELECT 静默失败、连接停在 AUTH 态，
            # 后续命令报 "command SEARCH illegal in state AUTH"
            try:
                imap.xatom("ID", '("name" "goi" "version" "0.2.3" "vendor" "goi")')
            except Exception as exc:
                log.debug("IMAP ID 未被服务器接受（不影响继续）：%s", exc)
            typ, _ = imap.select(folder)
            if typ != "OK":
                raise RuntimeError(
                    f"IMAP 选择文件夹失败（{folder}）：检查 imap_folder 配置或邮箱状态"
                )
            criteria = f'(UNSEEN FROM "{sender_filter}")'
            _, data = imap.search(None, criteria)
            for num in (data[0] or b"").split():
                _, msg_data = imap.fetch(num, "(RFC822)")
                raw = msg_data[0][1]
                yield email.message_from_bytes(raw)
                imap.store(num, "+FLAGS", "\\Seen")

    def _iter_messages_eml_dir(self) -> Iterable[Message]:
        eml_dir = Path(self.config.get("eml_dir", "demo/eml"))
        if not eml_dir.is_dir():
            log.warning("eml_dir 不存在：%s", eml_dir)
            return
        for path in sorted(eml_dir.glob("*.eml")):
            yield email.message_from_bytes(path.read_bytes())

    def fetch(self) -> Iterable[RawDocument]:
        mode = self.config.get("mode", "imap")
        messages = self._iter_messages_eml_dir() if mode == "eml_dir" else self._iter_messages_imap()
        for msg in messages:
            yield from parse_alert_email(msg, self.name)
