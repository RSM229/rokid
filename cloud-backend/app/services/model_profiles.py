"""按 provider+model 的推理 profile。

不同模型窗口/输出/思考/并发不同；不能用一个全局 context window 或 8192 输出。
环境变量 AGENT_MODEL_PROFILES_JSON 可覆盖默认值，格式：
{"provider|model": {"context_window":..., "max_output_tokens":..., "thinking":"none|low|high|max", "max_concurrency":4, "timeout_s":180}}
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any

DEFAULT_PROFILES: dict[tuple[str, str], "ModelProfile"] = {}


@dataclass(frozen=True)
class ModelProfile:
    provider: str
    model: str
    context_window: int
    max_output_tokens: int
    thinking: str  # none | low | high | max
    max_concurrency: int
    timeout_s: int = 180

    @property
    def thinking_enabled(self) -> bool:
        return self.thinking not in ("", "none", "disabled")


def _defaults() -> dict[tuple[str, str], ModelProfile]:
    return {
        # 官方 DeepSeek V4.1 Flash（百炼）：1M 上下文；输出保守 64K
        # 并发 32 来自官方 API 实测（32 并发 38.27 rps，0 错误），不是本地拐点。
        ("bailian", "deepseek-v4.1-flash-1017"): ModelProfile(
            "bailian", "deepseek-v4.1-flash-1017", 1_000_000, 65_536, "high", 32,
        ),
        # 本地 DeepSeek V4.1 Flash：端点 max_model_len=1048576；默认不思考；
        # 并发 16 来自本地端点 4/8/16 并发实测（16 并发 p95 4.1s、0 错误）。
        ("", "deepseek-v4.1-flash"): ModelProfile(
            "", "deepseek-v4.1-flash", 1_048_576, 16_384, "none", 16,
        ),
        # Qwen：provider 未返回窗口，保守 128K/16K；并发 16 来自 Qwen3.7 实测
        ("bailian", "qwen3.7-plus"): ModelProfile(
            "bailian", "qwen3.7-plus", 131_072, 16_384, "none", 16,
        ),
        ("bailian", "qwen3.8-flash"): ModelProfile(
            "bailian", "qwen3.8-flash", 131_072, 16_384, "none", 16,
        ),
    }


DEFAULT_PROFILES = _defaults()


def _load_overrides() -> dict[tuple[str, str], ModelProfile]:
    raw = os.getenv("AGENT_MODEL_PROFILES_JSON", "").strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        return {}
    out: dict[tuple[str, str], ModelProfile] = {}
    if not isinstance(data, dict):
        return out
    for key, value in data.items():
        if not isinstance(value, dict):
            continue
        provider, _, model = str(key).partition("|")
        base = DEFAULT_PROFILES.get((provider, model))
        try:
            out[(provider, model)] = ModelProfile(
                provider=provider,
                model=model,
                context_window=int(value.get("context_window", base.context_window if base else 131_072)),
                max_output_tokens=int(value.get("max_output_tokens", base.max_output_tokens if base else 16_384)),
                thinking=str(value.get("thinking", base.thinking if base else "none")),
                max_concurrency=int(value.get("max_concurrency", base.max_concurrency if base else 4)),
                timeout_s=int(value.get("timeout_s", base.timeout_s if base else 180)),
            )
        except (TypeError, ValueError):
            continue
    return out


def profile_for(provider: str | None, model: str | None) -> ModelProfile:
    p = str(provider or "")
    m = str(model or "")
    key = (p, m)
    override = _load_overrides()
    if key in override:
        return override[key]
    if key in DEFAULT_PROFILES:
        return DEFAULT_PROFILES[key]
    # 同模型不同 provider：优先精确；再按 model 找第一条。
    for candidate_key, profile in {**DEFAULT_PROFILES, **override}.items():
        if candidate_key[1] == m:
            return profile
    return ModelProfile(
        provider=p, model=m, context_window=131_072, max_output_tokens=16_384,
        thinking="none", max_concurrency=4,
    )


def output_budget(profile: ModelProfile, prompt_tokens: int, safety_tokens: int = 1024) -> int:
    available = profile.context_window - int(prompt_tokens or 0) - safety_tokens
    if available <= 0:
        return 1024
    return max(1024, min(profile.max_output_tokens, available))
