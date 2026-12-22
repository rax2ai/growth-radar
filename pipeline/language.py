"""语言识别：内置启发式（无外部依赖）。

策略：统计 CJK 字符占比与拉丁字母占比。
- CJK > 5% → zh
- 拉丁字母 > 50% → en
- 其他 → other
如需更高精度可安装 langdetect 并在 detect_language 中切换。
"""
from __future__ import annotations

import re

_CJK = re.compile(r"[一-鿿぀-ヿ가-힯]")
_LATIN = re.compile(r"[a-zA-Z]")


def detect_language(text: str) -> str:
    if not text:
        return "unknown"
    sample = text[:2000]
    total = len(sample)
    cjk = len(_CJK.findall(sample))
    latin = len(_LATIN.findall(sample))
    if cjk / total > 0.05:
        return "zh"
    if latin / total > 0.5:
        return "en"
    return "other"
