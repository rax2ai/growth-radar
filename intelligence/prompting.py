"""Prompt 加载与渲染：prompts/*.md 中的 {{var}} 占位符替换。"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"

_PLACEHOLDER = re.compile(r"\{\{(\w+)\}\}")


@lru_cache(maxsize=None)
def load_prompt(name: str) -> str:
    path = PROMPTS_DIR / f"{name}.md"
    if not path.is_file():
        raise FileNotFoundError(f"Prompt 不存在：{path}")
    return path.read_text(encoding="utf-8")


def render_prompt(name: str, **variables) -> str:
    template = load_prompt(name)

    def _sub(match):
        key = match.group(1)
        return str(variables.get(key, match.group(0)))

    return _PLACEHOLDER.sub(_sub, template)
