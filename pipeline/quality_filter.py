"""质量过滤：在进入 LLM 分析前剔除低价值内容，控制成本（§12.2）。

过滤规则（确定性，可调）：
- 长度过短（无实质内容）
- 纯链接 / 链接占比过高
- 常见噪音模式（招聘、广告、代码粘贴）
"""
from __future__ import annotations

import re

MIN_CONTENT_CHARS = 80
MAX_LINK_RATIO = 0.5

_URL_RE = re.compile(r"https?://\S+")
_NOISE_PATTERNS = [
    re.compile(r"\b(hiring|we are hiring|job opening|apply now)\b", re.IGNORECASE),
    re.compile(r"\b(buy now|discount code|promo code|affiliate)\b", re.IGNORECASE),
]
_CODE_RE = re.compile(r"(```|^\s*(def |class |import |function |const ))", re.MULTILINE)


def quality_check(text: str) -> tuple[bool, str]:
    """返回 (是否保留, 原因)。"""
    if not text:
        return False, "empty"

    stripped = text.strip()
    if len(stripped) < MIN_CONTENT_CHARS:
        return False, f"too_short({len(stripped)}<{MIN_CONTENT_CHARS})"

    urls = _URL_RE.findall(stripped)
    link_chars = sum(len(u) for u in urls)
    if urls and link_chars / len(stripped) > MAX_LINK_RATIO and len(stripped) < 300:
        return False, "link_only"

    for pattern in _NOISE_PATTERNS:
        if pattern.search(stripped):
            return False, f"noise({pattern.pattern[:30]})"

    # 大面积代码粘贴通常不是需求讨论
    if _CODE_RE.search(stripped) and len(stripped) > 2000:
        alpha = sum(c.isalpha() for c in stripped)
        if alpha / len(stripped) < 0.4:
            return False, "code_dump"

    return True, "ok"
