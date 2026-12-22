"""去重：内容哈希 + URL 规范化。

注意（方案文档 §7.7）：同一内容的转载和跨平台复制应尽量识别，避免重复计数。
V0.1 采用规范化文本 SHA-256；跨平台转载识别留待向量召回阶段增强。
"""
from __future__ import annotations

import hashlib
import re

from .normalize import normalize_text


def content_hash(text: str) -> str:
    normalized = normalize_text(text).lower()
    normalized = re.sub(r"\s+", " ", normalized)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


_TRACKING_PARAMS = re.compile(r"^(utm_|ref$|fbclid|gclid)", re.IGNORECASE)


def normalize_url(url: str) -> str:
    """去掉追踪参数、末尾斜杠、默认端口，用于跨来源同链接去重。"""
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

    try:
        parts = urlsplit(url.strip())
        query = urlencode(
            [(k, v) for k, v in parse_qsl(parts.query) if not _TRACKING_PARAMS.match(k)]
        )
        path = parts.path.rstrip("/") or "/"
        return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, query, ""))
    except Exception:
        return url.strip()
