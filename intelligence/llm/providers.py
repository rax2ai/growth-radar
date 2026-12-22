"""LLM Provider 抽象层（方案文档 §8.7：多模型 Provider 抽象，支持切换供应商）。

- OpenAICompatibleProvider：任何兼容 OpenAI Chat Completions 协议的供应商
  （OpenAI / DeepSeek / Moonshot / 本地 vLLM 等），通过 LLM_BASE_URL 切换
- 未配置 API Key 时 get_provider() 返回 None，智能层自动降级为离线启发式
- 内置预算守卫：月度花费超过 budget.yaml 上限时停止发起调用
"""
from __future__ import annotations

import json
import logging
import os
import re
from typing import Optional

import httpx
from pydantic import BaseModel, ValidationError

log = logging.getLogger("goi.llm")

_JSON_FENCE = re.compile(r"```(?:json)?\s*(\{.*\})\s*```", re.DOTALL)


class LLMError(Exception):
    pass


class BudgetExceeded(LLMError):
    pass


class BaseProvider:
    name = "base"

    def complete_json(self, task_type: str, prompt: str, schema: type[BaseModel],
                      model: Optional[str] = None) -> tuple[Optional[BaseModel], dict]:
        """返回 (解析后的 schema 实例, 调用元信息)。解析失败抛出 LLMError。"""
        raise NotImplementedError


class OpenAICompatibleProvider(BaseProvider):
    name = "openai_compatible"

    def __init__(self, base_url: str, api_key: str, default_model: str,
                 temperature: float = 0.2, timeout: float = 60.0):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.default_model = default_model
        self.temperature = temperature
        self.timeout = timeout

    def complete_json(self, task_type: str, prompt: str, schema: type[BaseModel],
                      model: Optional[str] = None) -> tuple[Optional[BaseModel], dict]:
        use_model = model or self.default_model
        payload = {
            "model": use_model,
            "temperature": self.temperature,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": "你是严谨的分析师，只输出合法 JSON。"},
                {"role": "user", "content": prompt},
            ],
        }
        try:
            with httpx.Client(timeout=self.timeout) as client:
                resp = client.post(
                    f"{self.base_url}/chat/completions",
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    json=payload,
                )
                resp.raise_for_status()
                data = resp.json()
        except httpx.HTTPError as exc:
            # 网络/HTTP 故障统一收敛为 LLMError，让上层 fallback 逻辑兜底
            raise LLMError(f"LLM HTTP 调用失败：{exc}") from exc

        usage = data.get("usage", {})
        choice = data["choices"][0]
        meta = {
            "provider": self.name,
            "model": use_model,
            "input_tokens": usage.get("prompt_tokens", 0),
            "output_tokens": usage.get("completion_tokens", 0),
            "finish_reason": choice.get("finish_reason"),
        }
        text = choice["message"]["content"]
        try:
            return self._parse(text, schema), meta
        except LLMError as exc:
            # finish_reason=length 说明输出被 max_tokens 截断，是排障关键信息
            raise LLMError(
                f"{exc} [finish_reason={meta['finish_reason']}, output_len={len(text)}]"
            ) from None

    @staticmethod
    def _parse(text: str, schema: type[BaseModel]) -> BaseModel:
        candidates = [text]
        fence = _JSON_FENCE.search(text)
        if fence:
            candidates.insert(0, fence.group(1))
        # 兜底：截取第一个 { 到最后一个 }，抢救首尾带杂质的输出
        start, end = text.find("{"), text.rfind("}")
        if 0 <= start < end:
            candidates.append(text[start:end + 1])
        for candidate in candidates:
            try:
                return schema.model_validate(json.loads(candidate))
            except (json.JSONDecodeError, ValidationError):
                continue
        raise LLMError(f"LLM 输出无法解析为 {schema.__name__}: {text[:300]}")


def get_provider(repo=None, budget_cfg: Optional[dict] = None) -> Optional[BaseProvider]:
    """工厂：未配置密钥时返回 None（离线启发式模式）。"""
    api_key = os.environ.get("LLM_API_KEY", "").strip()
    if not api_key:
        log.info("未配置 LLM_API_KEY，进入离线启发式模式")
        return None
    provider = OpenAICompatibleProvider(
        base_url=os.environ.get("LLM_BASE_URL", "https://api.openai.com/v1"),
        api_key=api_key,
        default_model=os.environ.get("LLM_MODEL_MAIN", "gpt-4o"),
    )
    if repo is not None and budget_cfg:
        limit = float(budget_cfg.get("budget", {}).get("monthly_limit_usd", 15))
        return BudgetGuard(provider, repo, limit)
    return provider


class BudgetGuard(BaseProvider):
    """预算守卫：代理真实 Provider，超预算即拒绝调用（§12.2）。"""

    name = "budget_guard"

    def __init__(self, inner: BaseProvider, repo, monthly_limit: float):
        self.inner = inner
        self.repo = repo
        self.monthly_limit = monthly_limit

    def complete_json(self, task_type, prompt, schema, model=None):
        spent = self.repo.month_spend_usd()
        if spent >= self.monthly_limit:
            raise BudgetExceeded(f"月度预算已用完：${spent:.2f} / ${self.monthly_limit:.2f}")
        result, meta = self.inner.complete_json(task_type, prompt, schema, model)
        # 成本估算：价格表可后续按供应商补充；先用保守默认值
        cost = (meta["input_tokens"] * 2.5 + meta["output_tokens"] * 10.0) / 1_000_000
        self.repo.log_model_run(
            provider=meta["provider"], model=meta["model"], task_type=task_type,
            input_tokens=meta["input_tokens"], output_tokens=meta["output_tokens"],
            cost_usd=cost, cache_hit=False, success=True,
        )
        return result, meta
