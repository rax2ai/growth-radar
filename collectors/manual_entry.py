"""人工录入通道（manual_entry，方案文档 §5.3）。

用途：Reddit Pro 巡检、Google site 搜索等场景发现的高价值帖子，
手动把 URL 交给系统。系统尝试抓取公开页面信息；失败时允许直接粘贴正文。

合规约束：所有经此入口的 document 标记 ingestion_method='manual'，
仅用于个人自用内部分析；不批量、不自动遍历，不替代任何 API。
"""
from __future__ import annotations

import logging
import re

import httpx

from pipeline.normalize import normalize_text

log = logging.getLogger("goi.collectors.manual_entry")

_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)


def fetch_page_text(url: str, timeout: float = 20.0) -> tuple[str, str]:
    """抓取公开页面，返回 (标题, 正文)。失败抛出异常，由调用方降级为粘贴模式。"""
    headers = {"User-Agent": "Mozilla/5.0 (compatible; goi/0.1; personal research)"}
    with httpx.Client(follow_redirects=True, timeout=timeout, headers=headers) as client:
        resp = client.get(url)
        resp.raise_for_status()
        html_text = resp.text
    title_match = _TITLE_RE.search(html_text)
    title = normalize_text(title_match.group(1)) if title_match else ""
    body = normalize_text(html_text)
    return title, body


def build_manual_document(url: str, pasted_text: str | None = None,
                          source_name: str = "manual_entry"):
    """返回 RawDocument；抓取失败且未粘贴正文时返回 None 并提示。"""
    from storage.models import RawDocument

    title, content = "", ""
    try:
        title, content = fetch_page_text(url)
    except Exception as exc:
        log.warning("页面抓取失败（%s）：%s", url, exc)
    if pasted_text:
        content = pasted_text if len(pasted_text) > len(content) else content
        if not title:
            title = pasted_text.strip().splitlines()[0][:200]
    if not content:
        return None
    return RawDocument(
        source=source_name,
        external_id=url,
        url=url,
        title=title or url,
        content=content,
        ingestion_method="manual",
    )
