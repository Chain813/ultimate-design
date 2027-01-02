"""LLM engine: local Ollama / DeepSeek API chat with streaming and RAG-augmented prompts.

Usage:
    from src.engines.llm_engine import call_llm_engine, call_llm_engine_stream
"""

import copy
import json as _json
import logging
import os
import re
import time
from typing import Any, Callable
from urllib.parse import urlparse
import uuid

import requests
from dotenv import load_dotenv

from src.config.loader import load_global_config
from src.utils.llm_monitor import metrics_scope, record_call
from src.utils.provider_usage import parse_provider_usage
from src.engines.gemini_image_engine import (
    get_configured_gemini_api_key,
    is_urban_draw_relay,
)

load_dotenv()

logger = logging.getLogger("ultimateDESIGN")

URBANDRAW_LLM_ENDPOINT = "https://draw.239020.xyz/v1/chat/completions"
DEFAULT_GEMINI_TEXT_MODEL = "gemini-helium"
GEMINI_TEXT_MODEL_ALIASES: dict[str, str] = {
    "gemini-4-hydrogen": "gemini-helium",
    "gemini-2.5-pro": "gemini-3.8-flash",
    "gemini-3.7-flash": "gemini-3.8-flash",
    "gemini-3.5-flash": "gemini-3.6-flash",
    "gemini-2.5-flash": "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite-preview": "gemini-3.1-flash-lite",
}
TEXT_MODEL_ALIASES: dict[str, str] = dict(GEMINI_TEXT_MODEL_ALIASES)
URBANDRAW_TEXT_MODELS: tuple[str, ...] = (
    "deepseek-flash",
    "gemini-helium",
    "gemini-4-neon",
    "gemini-4-carbon",
    "gemini-3.8-flash",
    "gemini-3.6-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-3.1-pro-preview",
    "gemini-3-flash-preview",
    "gemini-2.5-flash-lite",
    "gemini-4-hydrogen",
)
DEFAULT_URBANDRAW_TEXT_MODEL = "deepseek-flash"

_CHARGED_YUAN_RE = re.compile(r"^\d{1,8}(?:\.\d{1,6})?$")

_GEMINI_LEVEL_META: dict[str, tuple[str, str]] = {
    "minimal": ("Minimal", "极简思考，超低延迟，适合直答、提取与轻量任务"),
    "low": ("Low", "轻量思考，响应更快，适合日常问答与常规任务"),
    "medium": ("Medium", "均衡思考，兼顾响应速度与推理深度"),
    "high": ("High", "深度思考，适合复杂规划、代码工程与多步论证"),
    "xhigh": ("X-High", "极限深度思考，适合高难科研推导与复杂工程（消耗更多 Token）"),
}


def _build_gemini_thinking_levels(
    levels: tuple[str, ...],
    default_level: str,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for val in levels:
        label, desc = _GEMINI_LEVEL_META[val]
        out.append(
            {
                "value": val,
                "label": label,
                "desc": desc,
                "wire_key": "thinkingLevel",
                "wire_value": val,
                "include_thoughts": True,
                "is_default": val == default_level,
            }
        )
    return out


FALLBACK_TEXT_MODELS: tuple[dict[str, Any], ...] = (
    {
        "id": "deepseek-flash",
        "short_label": "DeepSeek Flash",
        "shortLabel": "DeepSeek Flash",
        "label": "DeepSeek Flash · 高性价比规划主力（1M 上下文）",
        "provider": "deepseek",
        "tier": "economy",
        "release_tag": "高性价比",
        "recommended": True,
        "context_window": "1M",
        "note": "极速响应 · 规划文本撰写、诊断分析与日常高频推演首选",
        "supports_vision": False,
        "supports_tools": True,
        "thinking_control": "effort",
        "default_thinking_level": "high",
        "thinking_levels": [
            {
                "value": "none",
                "label": "关闭",
                "desc": "关闭思考模式，直接快速输出答案",
                "wire_key": "reasoning_effort",
                "wire_value": "none",
                "include_thoughts": False,
                "is_default": False,
            },
            {
                "value": "low",
                "label": "Low",
                "desc": "轻量思考，加快回复速度",
                "wire_key": "reasoning_effort",
                "wire_value": "low",
                "include_thoughts": True,
                "is_default": False,
            },
            {
                "value": "high",
                "label": "High",
                "desc": "默认深度思考，适合规划推导与复杂分析",
                "wire_key": "reasoning_effort",
                "wire_value": "high",
                "include_thoughts": True,
                "is_default": True,
            },
            {
                "value": "max",
                "label": "Max",
                "desc": "最大深度思考，适合高难分析与复杂推理（消耗更多 Token）",
                "wire_key": "reasoning_effort",
                "wire_value": "max",
                "include_thoughts": True,
                "is_default": False,
            },
        ],
    },
    {
        "id": "gemini-helium",
        "short_label": "Gemini Helium",
        "shortLabel": "Gemini Helium",
        "label": "Gemini Helium · 最新 4 代主力（2026.12）",
        "provider": "gemini",
        "tier": "standard",
        "release_tag": "最新 4 代",
        "recommended": True,
        "context_window": "1M",
        "note": "最新日常主力 · 5 档可调思考、高速多模态读图、工具编排与高频对话",
        "supports_vision": True,
        "supports_tools": True,
        "thinking_control": "level",
        "default_thinking_level": "high",
        "thinking_levels": _build_gemini_thinking_levels(
            ("minimal", "low", "medium", "high", "xhigh"),
            "high",
        ),
    },
    {
        "id": "gemini-4-neon",
        "short_label": "Gemini 4 Neon",
        "shortLabel": "Gemini 4 Neon",
        "label": "Gemini 4 Neon · 均衡深度推演",
        "provider": "gemini",
        "tier": "pro",
        "release_tag": "4 代主力",
        "recommended": True,
        "context_window": "1M",
        "note": "深度分析 · 总体设计策略、复杂代码工程与多轮 Agent 推演",
        "supports_vision": True,
        "supports_tools": True,
        "thinking_control": "level",
        "default_thinking_level": "high",
        "thinking_levels": _build_gemini_thinking_levels(
            ("low", "medium", "high", "xhigh"),
            "high",
        ),
    },
    {
        "id": "gemini-4-carbon",
        "short_label": "Gemini 4 Carbon",
        "shortLabel": "Gemini 4 Carbon",
        "label": "Gemini 4 Carbon · 顶级旗舰推演",
        "provider": "gemini",
        "tier": "flagship",
        "release_tag": "4 代旗舰",
        "recommended": False,
        "context_window": "1M",
        "note": "最强旗舰 · 复杂软件工程、科研推导、控制性导则与高难论证",
        "supports_vision": True,
        "supports_tools": True,
        "thinking_control": "level",
        "default_thinking_level": "medium",
        "thinking_levels": _build_gemini_thinking_levels(
            ("low", "medium", "high"),
            "medium",
        ),
    },
    {
        "id": "gemini-3.8-flash",
        "short_label": "Gemini 3.8 Flash",
        "shortLabel": "Gemini 3.8 Flash",
        "label": "Gemini 3.8 Flash · 最新 3 代稳定 Flash",
        "provider": "gemini",
        "tier": "standard",
        "release_tag": "稳定 GA",
        "recommended": False,
        "context_window": "1M",
        "note": "最新 3 代 Flash · 长程代码工程、自主 Agent 与企业级任务（官方替代 2.5 Pro）",
        "supports_vision": True,
        "supports_tools": True,
        "thinking_control": "level",
        "default_thinking_level": "medium",
        "thinking_levels": _build_gemini_thinking_levels(
            ("low", "medium", "high"),
            "medium",
        ),
    },
    {
        "id": "gemini-3.6-flash",
        "short_label": "Gemini 3.6 Flash",
        "shortLabel": "Gemini 3.6 Flash",
        "label": "Gemini 3.6 Flash · 均衡稳定 Flash",
        "provider": "gemini",
        "tier": "standard",
        "release_tag": "稳定 GA",
        "recommended": False,
        "context_window": "1M",
        "note": "稳定 GA · 速度与多模态均衡的通用对话与 Agent 任务",
        "supports_vision": True,
        "supports_tools": True,
        "thinking_control": "level",
        "default_thinking_level": "medium",
        "thinking_levels": _build_gemini_thinking_levels(
            ("minimal", "low", "medium", "high"),
            "medium",
        ),
    },
    {
        "id": "gemini-3.5-flash-lite",
        "short_label": "Gemini 3.5 Flash-Lite",
        "shortLabel": "Gemini 3.5 Flash-Lite",
        "label": "Gemini 3.5 Flash-Lite · 最新省钱轻量主力",
        "provider": "gemini",
        "tier": "economy",
        "release_tag": "轻量",
        "recommended": False,
        "context_window": "1M",
        "note": "最新轻量 GA · 高频日常问答、翻译、多模态与轻度编码（官方替代 2.5 Flash）",
        "supports_vision": True,
        "supports_tools": True,
        "thinking_control": "level",
        "default_thinking_level": "minimal",
        "thinking_levels": _build_gemini_thinking_levels(
            ("minimal", "low", "medium", "high"),
            "minimal",
        ),
    },
    {
        "id": "gemini-3.1-flash-lite",
        "short_label": "Gemini 3.1 Flash-Lite",
        "shortLabel": "Gemini 3.1 Flash-Lite",
        "label": "Gemini 3.1 Flash-Lite · 极速轻量低价",
        "provider": "gemini",
        "tier": "economy",
        "release_tag": "低价 GA",
        "recommended": False,
        "context_window": "1M",
        "note": "超低延迟 GA · 批量摘要、分类、翻译与轻度问答（替代已关停 preview）",
        "supports_vision": True,
        "supports_tools": True,
        "thinking_control": "level",
        "default_thinking_level": "minimal",
        "thinking_levels": _build_gemini_thinking_levels(
            ("minimal", "low", "medium", "high"),
            "minimal",
        ),
    },
    {
        "id": "gemini-3.1-pro-preview",
        "short_label": "Gemini 3.1 Pro",
        "shortLabel": "Gemini 3.1 Pro",
        "label": "Gemini 3.1 Pro Preview · 3 代强推理长上下文",
        "provider": "gemini",
        "tier": "pro",
        "release_tag": "Preview",
        "recommended": False,
        "context_window": "1M",
        "note": "3 代 Pro · 复杂代码重构、长文档分析与多模态深度理解",
        "supports_vision": True,
        "supports_tools": True,
        "thinking_control": "level",
        "default_thinking_level": "high",
        "thinking_levels": _build_gemini_thinking_levels(
            ("low", "medium", "high"),
            "high",
        ),
    },
    {
        "id": "gemini-3-flash-preview",
        "short_label": "Gemini 3 Flash (Legacy)",
        "shortLabel": "Gemini 3 Flash (Legacy)",
        "label": "Gemini 3 Flash Preview · 经典低价 Flash",
        "provider": "gemini",
        "tier": "standard",
        "release_tag": "经典预览",
        "recommended": False,
        "context_window": "1M",
        "note": "经典 Flash 预览版 · 兼容老客户端配置（新项目推荐 Gemini Helium 或 3.5 Flash-Lite）",
        "supports_vision": True,
        "supports_tools": True,
        "thinking_control": "level",
        "default_thinking_level": "high",
        "thinking_levels": _build_gemini_thinking_levels(
            ("minimal", "low", "medium", "high"),
            "high",
        ),
    },
    {
        "id": "gemini-2.5-flash-lite",
        "short_label": "Gemini 2.5 Flash-Lite",
        "shortLabel": "Gemini 2.5 Flash-Lite",
        "label": "Gemini 2.5 Flash-Lite · 旧版极致低价（限老项目）",
        "provider": "gemini",
        "tier": "economy",
        "release_tag": "旧版兼容",
        "recommended": False,
        "context_window": "1M",
        "note": "2.5 代旧版兼容 · 超低价批量文本处理（Google 限制仅曾使用过的项目可用）",
        "supports_vision": True,
        "supports_tools": True,
        "thinking_control": "budget",
        "default_thinking_level": "off",
        "thinking_levels": [
            {
                "value": "off",
                "label": "关闭",
                "desc": "官方默认关闭思考，极速低耗响应（thinkingBudget: 0）",
                "wire_key": "thinkingBudget",
                "wire_value": 0,
                "include_thoughts": False,
                "is_default": True,
            },
            {
                "value": "dynamic",
                "label": "动态",
                "desc": "按任务复杂度自动分配思考预算（thinkingBudget: -1）",
                "wire_key": "thinkingBudget",
                "wire_value": -1,
                "include_thoughts": True,
                "is_default": False,
            },
        ],
    },
)

_FALLBACK_TEXT_MODEL_MAP: dict[str, dict[str, Any]] = {
    item["id"]: item for item in FALLBACK_TEXT_MODELS
}

_THINKING_EFFORT_PROVIDERS = frozenset({
    "urbandraw",
    "urbandraw_relay",
    "gemini",
    "gemini_direct",
    "deepseek",
})


def get_fallback_text_models() -> list[dict[str, Any]]:
    """Return a deep copy of the official 11-model fallback text catalog."""
    return copy.deepcopy(list(FALLBACK_TEXT_MODELS))


def resolve_canonical_text_model(model_id: str | None) -> str:
    """Strip optional `models/` prefix and map known legacy aliases to canonical IDs."""
    raw = str(model_id or "").strip()
    if not raw:
        return ""
    if raw.startswith("models/"):
        raw = raw[len("models/"):]
    return TEXT_MODEL_ALIASES.get(raw, raw)


def get_text_model_spec(model_id: str | None) -> dict[str, Any] | None:
    """Return the official text model spec dict for `model_id` (or None if unknown)."""
    canonical_id = resolve_canonical_text_model(model_id)
    if not canonical_id:
        return None
    return _FALLBACK_TEXT_MODEL_MAP.get(canonical_id)


def normalize_thinking_level_for_model(
    model_id: str | None,
    thinking_level: str | None,
) -> str | None:
    """Validate and canonicalize a UI thinking level against the model's official tiers."""
    if thinking_level is None:
        return None
    clean = str(thinking_level).strip().lower()
    if not clean:
        return None
    if clean in ("x-high", "x_high"):
        clean = "xhigh"

    spec = get_text_model_spec(model_id)
    if spec is None:
        return None

    control = spec.get("thinking_control")
    allowed = [str(opt["value"]).lower() for opt in (spec.get("thinking_levels") or ())]
    if control == "budget":
        if clean in ("off", "none", "0"):
            return "off"
        if clean in ("dynamic", "-1", "auto"):
            return "dynamic"
        return None
    if control == "effort":
        if clean == "off":
            clean = "none"
        return clean if clean in allowed else None
    return clean if clean in allowed else None


def normalize_text_model_thinking_effort(
    model_id: str | None,
    thinking_level: str | None,
    provider_kind: str = "urbandraw_relay",
) -> str | None:
    """Map `(model_id, thinking_level, provider_kind)` to a safe OpenAI `reasoning_effort` value.

    Returns `None` (omit field) when the provider does not support `reasoning_effort` or
    the requested tier is unsupported for `model_id`, guaranteeing zero invalid upstream 400s.
    """
    prov = str(provider_kind or "").strip().lower()
    if prov not in _THINKING_EFFORT_PROVIDERS:
        return None
    if thinking_level is None:
        return None
    clean = str(thinking_level).strip().lower()
    if not clean:
        return None
    if clean in ("x-high", "x_high"):
        clean = "xhigh"

    spec = get_text_model_spec(model_id)
    if spec is None:
        return None

    control = spec.get("thinking_control")
    if prov == "deepseek" and control != "effort":
        return None
    if control == "level":
        allowed = {str(opt["value"]).lower() for opt in (spec.get("thinking_levels") or ())}
        return clean if clean in allowed else None

    if control == "budget":
        # Official Gemini 2.5 OpenAI-compat mapping: off -> none, dynamic -> medium; never xhigh/max
        if clean in ("off", "none", "0"):
            return "none"
        if clean in ("dynamic", "-1", "auto", "medium"):
            return "medium"
        if clean in ("minimal", "low", "high"):
            return clean
        return None

    if control == "effort":
        if prov not in ("urbandraw", "urbandraw_relay", "deepseek"):
            return None
        if clean == "off":
            clean = "none"
        allowed = {str(opt["value"]).lower() for opt in (spec.get("thinking_levels") or ())}
        return clean if clean in allowed else None

    return None


def _provider_usage_to_dict(usage: Any) -> dict[str, int] | None:
    """Convert a valid `ProviderUsage` into a sparse dict without fabricating missing zeros."""
    if usage is None or getattr(usage, "invalid", False):
        return None
    out: dict[str, int] = {}
    for field in (
        "input_tokens",
        "cache_read_tokens",
        "cache_write_tokens",
        "thought_tokens",
        "output_tokens",
        "total_tokens",
    ):
        val = getattr(usage, field, None)
        if type(val) is int and val >= 0:
            out[field] = val
    return out or None


def _parse_charged_yuan_header(headers: Any) -> str | None:
    if not headers or not hasattr(headers, "get"):
        return None
    raw = headers.get("X-UD-Charged-Yuan") or headers.get("x-ud-charged-yuan")
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    return cleaned if _CHARGED_YUAN_RE.fullmatch(cleaned) else None

_LLM_DEVICE_TOKEN_PROVIDER: Callable[[str], str] | None = None


def register_urban_draw_llm_token_provider(provider: Callable[[str], str] | None) -> None:
    """Register an in-memory host-scoped UrbanDraw device token provider for keyless LLM calls."""
    global _LLM_DEVICE_TOKEN_PROVIDER
    _LLM_DEVICE_TOKEN_PROVIDER = provider


LLM_UNCONFIGURED_MESSAGE = (
    "未连接 AI 大模型服务，请先在右上角「设置」中一键登录 UrbanDraw 云端账号，或配置个人 API Key / 本地 Ollama。"
)

_LLM_ERROR_PREFIXES = (
    "错误：未配置 DEEPSEEK_API_KEY",
    "未配置 DEEPSEEK_API_KEY",
    "未连接 AI 大模型服务",
    "【UrbanDraw 余额不足】",
    "DeepSeek 报错:",
    "无法连接到 DeepSeek API",
    "LLM 引擎异常:",
    "DeepSeek API 请求超时",
)


def is_llm_error_text(text: str | None) -> bool:
    """Return True when `text` is empty or matches an upstream LLM error marker."""
    if not text or not isinstance(text, str):
        return True
    s = text.strip()
    if not s:
        return True
    return any(s.startswith(marker) or marker in s[:180] for marker in _LLM_ERROR_PREFIXES)


def is_local_ollama_endpoint(api_url: str) -> bool:
    """Return True when api_url explicitly targets a local Ollama daemon (port 11434 on loopback)."""
    raw = str(api_url or "").strip()
    if not raw:
        return False
    try:
        parsed = urlparse(raw)
    except Exception:
        return False
    return (
        parsed.scheme in ("http", "https")
        and (parsed.hostname or "").lower() in ("127.0.0.1", "localhost", "::1")
        and parsed.port == 11434
    )


def _normalize_chat_endpoint(api_url: str) -> str:
    """Normalize OpenAI-compatible base URLs (e.g. .../v1), UrbanDraw origins, or bare Ollama roots."""
    raw = str(api_url or "").strip().rstrip("/")
    if not raw:
        return "https://api.deepseek.com/chat/completions"
    if raw.endswith("/v1") or raw.endswith("/v1beta"):
        return f"{raw}/chat/completions"
    if is_urban_draw_relay(raw):
        parsed = urlparse(raw)
        if not parsed.path or parsed.path == "/":
            return f"{raw}/v1/chat/completions"
    if is_local_ollama_endpoint(raw):
        parsed = urlparse(raw)
        if not parsed.path or parsed.path == "/":
            return f"{raw}/v1/chat/completions"
    return raw


def _resolve_api_model(api_url: str, model: str) -> str:
    """Map logical internal model names to effective endpoint model IDs (UrbanDraw / DeepSeek / UD_LLM_MODEL)."""
    from src.config.user_settings import get_effective_setting

    logical_defaults = ("deepseek-v4-pro", "deepseek-v4-flash", "deepseek-chat", "deepseek-reasoner")
    env_model = (
        os.environ.get("UD_LLM_MODEL", "").strip()
        or str(get_effective_setting("LLM_MODEL", "") or "").strip()
    )

    if is_urban_draw_relay(api_url):
        clean_req = str(model or "").strip()
        if clean_req in URBANDRAW_TEXT_MODELS:
            return clean_req
        canonical_req = resolve_canonical_text_model(clean_req)
        if canonical_req in URBANDRAW_TEXT_MODELS:
            return canonical_req
        if env_model in URBANDRAW_TEXT_MODELS:
            return env_model
        canonical_env = resolve_canonical_text_model(env_model)
        if canonical_env in URBANDRAW_TEXT_MODELS:
            return canonical_env
        return DEFAULT_URBANDRAW_TEXT_MODEL

    legacy_defaults = ("deepseek-v4-pro", "deepseek-v4-flash")
    if env_model in URBANDRAW_TEXT_MODELS:
        env_model = ""
    if env_model and model in legacy_defaults:
        if "api.deepseek.com" in str(api_url or "").lower() and env_model in legacy_defaults:
            return "deepseek-chat"
        return env_model
    if "api.deepseek.com" in str(api_url or "").lower():
        if model in legacy_defaults or str(model or "").strip().lower().startswith("gemini-"):
            return "deepseek-chat"
    return model


# ═══════════════════════════════════════════
# Ollama / UrbanDraw / DeepSeek API callers
# ═══════════════════════════════════════════

_PLACEHOLDER_API_KEYS = {
    "",
    "YOUR_DEEPSEEK_API_KEY",
    "your_deepseek_api_key",
    "PLACEHOLDER",
}


class LLMNotConfiguredError(RuntimeError):
    """Raised when an online LLM call is requested without a valid API key, UrbanDraw session, or local Ollama."""


def _is_valid_manual_llm_key(raw_key: str) -> bool:
    key = str(raw_key or "").strip()
    if not key or key in _PLACEHOLDER_API_KEYS or key.upper().startswith("YOUR_") or "****" in key:
        return False
    return True


def resolve_llm_api_key_for_url(api_url: str | None = None) -> str:
    """Resolve effective credential for `api_url` without ever leaking UrbanDraw tokens to non-relay hosts."""
    from src.config.user_settings import DEFAULT_SETTINGS, get_effective_setting

    target_url = str(
        api_url
        if api_url is not None
        else get_effective_setting("LLM_API_URL", DEFAULT_SETTINGS["LLM_API_URL"])
    ).strip()

    if is_urban_draw_relay(target_url):
        provider = _LLM_DEVICE_TOKEN_PROVIDER
        if provider is not None:
            try:
                dev_token = str(provider(target_url) or "").strip()
                if dev_token:
                    return dev_token
            except Exception:
                pass
        manual_llm = str(get_effective_setting("DEEPSEEK_API_KEY", "") or "").strip()
        if _is_valid_manual_llm_key(manual_llm) and manual_llm.startswith(("ud_live_", "ud_dev_")):
            return manual_llm
        manual_gem = get_configured_gemini_api_key()
        if manual_gem and manual_gem.startswith(("ud_live_", "ud_dev_")):
            return manual_gem
        return ""

    manual_llm = str(get_effective_setting("DEEPSEEK_API_KEY", "") or "").strip()
    return manual_llm if _is_valid_manual_llm_key(manual_llm) else ""


def is_llm_configured() -> bool:
    """Return True when a local Ollama endpoint, active UrbanDraw session, or valid API key is configured."""
    from src.config.user_settings import get_effective_setting

    api_url = str(get_effective_setting("LLM_API_URL", "") or "").strip()
    if is_local_ollama_endpoint(api_url):
        return True

    return bool(resolve_llm_api_key_for_url(api_url))


def _extract_relay_error_message(response: requests.Response) -> str:
    try:
        body = response.json()
        if isinstance(body, dict):
            err = body.get("error")
            if isinstance(err, dict) and err.get("message"):
                return str(err["message"]).strip()
            if isinstance(err, str) and err.strip():
                return err.strip()
            if body.get("message"):
                return str(body["message"]).strip()
    except Exception:
        pass
    return (response.text or "").strip()[:240]


def _usage_context(url: str, messages: list) -> tuple[str, int | None]:
    if is_urban_draw_relay(url):
        provider = "urbandraw"
    elif is_local_ollama_endpoint(url):
        provider = "ollama"
    else:
        provider = {"api.deepseek.com": "deepseek", "api.openai.com": "openai",
                    "generativelanguage.googleapis.com": "gemini"}.get(urlparse(url).hostname, "compatible")
    # No character estimate for non-text input. Do not send content or endpoint URLs to diagnostics.
    if any(not isinstance(m, dict) or not isinstance(m.get("content"), str) for m in messages):
        return provider, None
    return provider, sum(len(m["content"]) for m in messages)


def call_llm_engine(prompt: str, system_prompt: str = "你是一位专业的城市规划专家。",
                    model: str = "deepseek-v4-pro", history: list | None = None,
                    timeout_override: int | None = None, max_attempts: int = 3) -> str:
    """Call configured LLM endpoint (non-streaming). Raises LLMNotConfiguredError when unconfigured."""
    if not is_llm_configured():
        raise LLMNotConfiguredError(LLM_UNCONFIGURED_MESSAGE)

    scope = metrics_scope()
    t0 = time.time()
    # RAG augmentation -- graceful degradation on failure
    try:
        system_prompt = _augment_with_rag(prompt, system_prompt)
    except Exception:
        logger.warning("RAG augmentation failed, proceeding without policy context")
    config = load_global_config()

    from src.config.user_settings import get_effective_setting
    llm_cfg = config.get("engines", {}).get("llm", {})
    url = _normalize_chat_endpoint(
        get_effective_setting("LLM_API_URL", llm_cfg.get("api_url", "https://api.deepseek.com/chat/completions"))
    )
    if timeout_override is not None:
        timeout_val = max(1, int(timeout_override))
    else:
        timeout_val = max(int(llm_cfg.get("timeout", 120) or 120), 185 if is_urban_draw_relay(url) else 120)
    api_key = resolve_llm_api_key_for_url(url)
    relay_mode = is_urban_draw_relay(url, api_key)

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    messages = [{"role": "system", "content": system_prompt}]
    if history:
        messages.extend(history)
    messages.append({"role": "user", "content": prompt})

    provider, input_chars = _usage_context(url, messages)
    resolved_model = _resolve_api_model(url, model)
    payload = {
        "model": resolved_model,
        "messages": messages,
        "stream": False,
    }

    observed = None
    outcome = "error"
    attempts_limit = max(1, int(max_attempts))
    res_text = ""
    for attempt in range(attempts_limit):
        req_headers = dict(headers)
        if relay_mode:
            req_headers["Idempotency-Key"] = f"llm_{uuid.uuid4().hex}"
        try:
            response = requests.post(url, headers=req_headers, json=payload, timeout=timeout_val)
            if response.status_code == 200:
                body = response.json()
                res_text = (
                    body.get("choices", [{}])[0].get("message", {}).get("content", "")
                    if "choices" in body
                    else body.get("message", {}).get("content", "")
                )
                if not body.get("error") and isinstance(res_text, str) and res_text.strip():
                    observed = parse_provider_usage(body, native="message" in body and "choices" not in body)
                    outcome = "completed"
                break
            if relay_mode and response.status_code == 402:
                msg = _extract_relay_error_message(response)
                res_text = f"【UrbanDraw 余额不足】{msg or '请先点击顶部或设置中的充值按钮补充余额后重试。'}"
                break
            if relay_mode:
                msg = _extract_relay_error_message(response)
                res_text = f"LLM 引擎异常: UrbanDraw HTTP {response.status_code} - {msg}"
            else:
                res_text = f"DeepSeek \u62a5\u9519: {response.status_code} - {response.text}"
            if response.status_code >= 500:
                if attempt + 1 < attempts_limit:
                    backoff = min(2 ** attempt, 16)
                    logger.warning("LLM server error %d, retry %d/%d in %ds",
                                   response.status_code, attempt + 1, attempts_limit, backoff)
                    time.sleep(backoff)
                    continue
                break
            break  # Client errors (4xx) are not retryable
        except requests.exceptions.ConnectionError:
            if attempt + 1 < attempts_limit:
                backoff = min(2 ** attempt, 16)
                logger.warning("DeepSeek connection failed, retry %d/%d in %ds",
                               attempt + 1, attempts_limit, backoff)
                time.sleep(backoff)
            else:
                break
        except requests.exceptions.Timeout:
            logger.warning("DeepSeek request timed out after %ds", timeout_val)
            res_text = f"DeepSeek API \u8bf7\u6c42\u8d85\u65f6\uff08{timeout_val}s\uff09\uff0c\u8bf7\u7a0d\u540e\u91cd\u8bd5\u6216\u589e\u5927 config.yaml \u4e2d\u7684 timeout\u3002"
            break
        except Exception as e:
            logger.warning("DeepSeek call failed")
            res_text = f"\u65e0\u6cd5\u8fde\u63a5\u5230 DeepSeek API: {e}"
            break

    if not res_text:
        res_text = "\u65e0\u6cd5\u8fde\u63a5\u5230 DeepSeek API\uff0c\u8bf7\u68c0\u67e5\u7f51\u7edc\u6216\u4ee3\u7406\u8bbe\u7f6e\u3002"

    latency = time.time() - t0
    record_call(scope=scope, model=resolved_model, provider=provider, streamed=False, latency=latency,
                input_chars=input_chars, output_chars=len(res_text), outcome=outcome, usage=observed)
    return res_text


def call_llm_engine_stream(prompt: str, system_prompt: str = "你是一位专业的城市规划专家。",
                           model: str = "deepseek-v4-pro", history: list | None = None):
    """Call configured LLM endpoint (streaming generator). Raises LLMNotConfiguredError when unconfigured."""
    if not is_llm_configured():
        raise LLMNotConfiguredError(LLM_UNCONFIGURED_MESSAGE)

    scope = metrics_scope()
    t0 = time.time()
    # RAG augmentation -- graceful degradation on failure
    try:
        system_prompt = _augment_with_rag(prompt, system_prompt)
    except Exception:
        logger.warning("RAG augmentation failed in stream mode, proceeding without policy context")
    config = load_global_config()

    from src.config.user_settings import get_effective_setting
    llm_cfg = config.get("engines", {}).get("llm", {})
    url = _normalize_chat_endpoint(
        get_effective_setting("LLM_API_URL", llm_cfg.get("api_url", "https://api.deepseek.com/chat/completions"))
    )
    timeout_val = max(int(llm_cfg.get("timeout", 120) or 120), 185 if is_urban_draw_relay(url) else 120)
    api_key = resolve_llm_api_key_for_url(url)
    relay_mode = is_urban_draw_relay(url, api_key)

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    if relay_mode:
        headers["Idempotency-Key"] = f"llm_{uuid.uuid4().hex}"

    messages = [{"role": "system", "content": system_prompt}]
    if history:
        messages.extend(history)
    messages.append({"role": "user", "content": prompt})

    provider, input_chars = _usage_context(url, messages)
    resolved_model = _resolve_api_model(url, model)
    payload = {
        "model": resolved_model,
        "messages": messages,
        "stream": True,
    }

    def _stream_gen():
        observed = ttft_ms = None
        output_chars = 0
        outcome = "error"
        invalid = False
        started = time.monotonic()
        try:
            response = requests.post(url, headers=headers, json=payload, timeout=(10, timeout_val), stream=True)
            if response.status_code == 200:
                outcome = "incomplete"
                for line in response.iter_lines():
                    if line:
                        decoded_line = line.decode('utf-8')
                        if decoded_line.startswith("data: "):
                            data_str = decoded_line[6:]
                            if data_str.strip() == "[DONE]":
                                if ttft_ms is not None and not invalid:
                                    outcome = "completed"
                                break
                            try:
                                chunk = _json.loads(data_str)
                                # Final usage-only frames often have choices=[]; never sum repeated snapshots.
                                counters = parse_provider_usage(chunk)
                                choices = chunk.get("choices") or []
                                delta = choices[0].get("delta", {}) if choices else {}
                                token = delta.get("content", "")
                                if counters is not None or token or delta.get("reasoning_content"):
                                    observed = counters
                                if chunk.get("error"):
                                    invalid = True
                                if token:
                                    if ttft_ms is None and token.strip():
                                        ttft_ms = round((time.monotonic() - started) * 1000)
                                    output_chars += len(token)
                                    yield token
                            except _json.JSONDecodeError:
                                invalid = True
                                continue
                        elif decoded_line.startswith("{"):
                            # Ollama native /api/chat NDJSON stream fallback
                            try:
                                chunk = _json.loads(decoded_line)
                                counters = parse_provider_usage(chunk, native=True)
                                token = chunk.get("message", {}).get("content", "")
                                if counters is not None or token:
                                    observed = counters
                                if chunk.get("error"):
                                    invalid = True
                                if token:
                                    if ttft_ms is None and token.strip():
                                        ttft_ms = round((time.monotonic() - started) * 1000)
                                    output_chars += len(token)
                                    yield token
                                if chunk.get("done"):
                                    if chunk["done"] is True and ttft_ms is not None and not invalid:
                                        outcome = "completed"
                                    break
                            except _json.JSONDecodeError:
                                invalid = True
                                continue
            elif relay_mode and response.status_code == 402:
                msg = _extract_relay_error_message(response)
                err = f"【UrbanDraw 余额不足】{msg or '请先前往充值后再试。'}"
                yield err
            elif relay_mode:
                msg = _extract_relay_error_message(response)
                err = f"LLM 引擎异常: UrbanDraw HTTP {response.status_code} - {msg}"
                yield err
            else:
                err = f"DeepSeek 报错: {response.status_code} - {response.text}"
                yield err
        except requests.exceptions.ConnectionError:
            err = "无法连接到 DeepSeek API，请检查网络或代理设置。"
            outcome = "error"
            yield err
        except Exception as e:
            logger.warning("DeepSeek stream call failed")
            err = f"LLM 引擎异常: {e!s}"
            outcome = "error"
            yield err
        finally:
            record_call(scope=scope, model=resolved_model, provider=provider, streamed=True,
                        input_chars=input_chars, output_chars=output_chars, outcome=outcome,
                        latency=time.time() - t0, usage=observed, ttft_ms=ttft_ms)

    return _stream_gen()


def call_llm_engine_stream_events(
    prompt: str,
    system_prompt: str = "你是一位专业的城市规划专家。",
    model: str = "deepseek-v4-pro",
    history: list | None = None,
    thinking_level: str | None = None,
):
    """Structured streaming generator yielding `thought`, `token`, `meta`, and `error` events.

    Preserves `call_llm_engine_stream()` untouched for legacy callers while enabling:
    - Per-model validated `reasoning_effort` forwarding (zero invalid upstream 400s)
    - `stream_options: {"include_usage": True}` on OpenAI-compatible endpoints
    - Real `delta.reasoning_content` thoughts + honest sparse `usage` + `X-UD-Charged-Yuan`
    """
    if not is_llm_configured():
        raise LLMNotConfiguredError(LLM_UNCONFIGURED_MESSAGE)

    scope = metrics_scope()
    t0 = time.time()
    try:
        system_prompt = _augment_with_rag(prompt, system_prompt)
    except Exception:
        logger.warning("RAG augmentation failed in structured stream mode, proceeding without policy context")
    config = load_global_config()

    from src.config.user_settings import get_effective_setting
    llm_cfg = config.get("engines", {}).get("llm", {})
    url = _normalize_chat_endpoint(
        get_effective_setting("LLM_API_URL", llm_cfg.get("api_url", "https://api.deepseek.com/chat/completions"))
    )
    timeout_val = max(int(llm_cfg.get("timeout", 120) or 120), 185 if is_urban_draw_relay(url) else 120)
    api_key = resolve_llm_api_key_for_url(url)
    relay_mode = is_urban_draw_relay(url, api_key)
    local_ollama = is_local_ollama_endpoint(url)

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    if relay_mode:
        headers["Idempotency-Key"] = f"llm_{uuid.uuid4().hex}"

    messages = [{"role": "system", "content": system_prompt}]
    if history:
        messages.extend(history)
    messages.append({"role": "user", "content": prompt})

    provider, input_chars = _usage_context(url, messages)
    resolved_model = _resolve_api_model(url, model)
    canonical_thinking = normalize_thinking_level_for_model(resolved_model, thinking_level)
    reasoning_effort = normalize_text_model_thinking_effort(
        resolved_model,
        thinking_level,
        provider_kind=provider,
    )

    payload: dict[str, Any] = {
        "model": resolved_model,
        "messages": messages,
        "stream": True,
    }
    if not local_ollama:
        payload["stream_options"] = {"include_usage": True}
    if reasoning_effort is not None:
        payload["reasoning_effort"] = reasoning_effort
        if resolved_model == "deepseek-flash":
            payload["thinking"] = {"type": "disabled" if reasoning_effort == "none" else "enabled"}

    def _event_gen():
        observed = ttft_ms = None
        output_chars = 0
        outcome = "error"
        invalid = False
        had_error = False
        response_model = resolved_model
        charged_yuan: str | None = None
        started = time.monotonic()
        try:
            response = requests.post(url, headers=headers, json=payload, timeout=(10, timeout_val), stream=True)
            charged_yuan = _parse_charged_yuan_header(getattr(response, "headers", None))
            if response.status_code == 200:
                outcome = "incomplete"
                for line in response.iter_lines():
                    if not line:
                        continue
                    decoded_line = line.decode("utf-8") if isinstance(line, (bytes, bytearray)) else str(line)
                    if decoded_line.startswith("data: "):
                        data_str = decoded_line[6:]
                        if data_str.strip() == "[DONE]":
                            if ttft_ms is not None and not invalid:
                                outcome = "completed"
                            break
                        try:
                            chunk = _json.loads(data_str)
                            if isinstance(chunk, dict) and isinstance(chunk.get("model"), str) and chunk["model"].strip():
                                response_model = chunk["model"].strip()
                            counters = parse_provider_usage(chunk)
                            choices = chunk.get("choices") or []
                            delta = choices[0].get("delta", {}) if choices and isinstance(choices[0], dict) else {}
                            if not isinstance(delta, dict):
                                delta = {}
                            thought_piece = delta.get("reasoning_content") or delta.get("reasoning") or ""
                            token = delta.get("content", "") or ""
                            if counters is not None or token or thought_piece:
                                if counters is not None:
                                    observed = counters
                            if chunk.get("error"):
                                invalid = True
                            if isinstance(thought_piece, str) and thought_piece:
                                yield {"type": "thought", "text": thought_piece}
                            if isinstance(token, str) and token:
                                if ttft_ms is None and token.strip():
                                    ttft_ms = round((time.monotonic() - started) * 1000)
                                output_chars += len(token)
                                yield {"type": "token", "text": token}
                        except _json.JSONDecodeError:
                            invalid = True
                            continue
                    elif decoded_line.startswith("{"):
                        try:
                            chunk = _json.loads(decoded_line)
                            if isinstance(chunk, dict) and isinstance(chunk.get("model"), str) and chunk["model"].strip():
                                response_model = chunk["model"].strip()
                            counters = parse_provider_usage(chunk, native=True)
                            msg = chunk.get("message") if isinstance(chunk.get("message"), dict) else {}
                            thought_piece = msg.get("thinking") or msg.get("reasoning_content") or ""
                            token = msg.get("content", "") or ""
                            if counters is not None:
                                observed = counters
                            if chunk.get("error"):
                                invalid = True
                            if isinstance(thought_piece, str) and thought_piece:
                                yield {"type": "thought", "text": thought_piece}
                            if isinstance(token, str) and token:
                                if ttft_ms is None and token.strip():
                                    ttft_ms = round((time.monotonic() - started) * 1000)
                                output_chars += len(token)
                                yield {"type": "token", "text": token}
                            if chunk.get("done"):
                                if chunk["done"] is True and ttft_ms is not None and not invalid:
                                    outcome = "completed"
                                break
                        except _json.JSONDecodeError:
                            invalid = True
                            continue
                if not had_error:
                    yield {
                        "type": "meta",
                        "model": response_model,
                        "thinking_level": canonical_thinking,
                        "reasoning_effort": reasoning_effort,
                        "usage": _provider_usage_to_dict(observed),
                        "charged_yuan": charged_yuan,
                    }
            elif relay_mode and response.status_code == 402:
                had_error = True
                msg = _extract_relay_error_message(response)
                yield {"type": "error", "message": f"【UrbanDraw 余额不足】{msg or '请先前往充值后再试。'}"}
            elif relay_mode:
                had_error = True
                msg = _extract_relay_error_message(response)
                yield {"type": "error", "message": f"LLM 引擎异常: UrbanDraw HTTP {response.status_code} - {msg}"}
            else:
                had_error = True
                yield {"type": "error", "message": f"DeepSeek 报错: {response.status_code} - {response.text}"}
        except requests.exceptions.ConnectionError:
            had_error = True
            outcome = "error"
            yield {"type": "error", "message": "无法连接到 DeepSeek API，请检查网络或代理设置。"}
        except Exception as e:
            had_error = True
            logger.warning("Structured LLM stream call failed")
            outcome = "error"
            yield {"type": "error", "message": f"LLM 引擎异常: {e!s}"}
        finally:
            record_call(
                scope=scope,
                model=resolved_model,
                provider=provider,
                streamed=True,
                input_chars=input_chars,
                output_chars=output_chars,
                outcome=outcome,
                latency=time.time() - t0,
                usage=observed,
                ttft_ms=ttft_ms,
            )

    return _event_gen()


def _augment_with_rag(prompt: str, system_prompt: str) -> str:
    """Append top RAG chunks to system prompt, separating local/national statutes from cross-city precedents."""
    from src.engines.rag_engine import retrieve_rag_context
    # Extract proposal if present to keep the RAG search query clean and cacheable
    search_query = prompt
    if "策划议题：" in prompt:
        parts = prompt.split("策划议题：", 1)
        search_query = parts[1].split("\n", 1)[0].strip()
        if not search_query:
            search_query = parts[1][:200].strip()

    best_chunks = retrieve_rag_context(search_query, top_k=3)
    if best_chunks:
        from src.config.site import get_site_city
        city = get_site_city() or "属地"
        local_chunks = [c for c in best_chunks if not str(c[2]).startswith("异地参考先例:")]
        ref_chunks = [c for c in best_chunks if str(c[2]).startswith("异地参考先例:")]

        if local_chunks:
            local_ctx = "\n\n".join(f"[{c[2]}]: {c[1]}" for c in local_chunks)
            system_prompt += f"\n\n【国家规范与本地({city})规划条例检索片段（请严格遵守）】：\n{local_ctx}"
        if ref_chunks:
            ref_ctx = "\n\n".join(f"[{c[2]}]: {c[1]}" for c in ref_chunks)
            system_prompt += (
                "\n\n【异地同类历史街区参考范例（仅借鉴导则体例与分析方法，严禁照搬其地名与限高/容积率数值）】：\n"
                f"{ref_ctx}"
            )
    return system_prompt
