"""LLM engine: local Ollama / DeepSeek API chat with streaming and RAG-augmented prompts.

Usage:
    from src.engines.llm_engine import call_llm_engine, call_llm_engine_stream
"""

import json as _json
import logging
import os
import time
from typing import Callable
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
}
URBANDRAW_TEXT_MODELS: tuple[str, ...] = (
    "deepseek-flash",
    "gemini-helium",
    "gemini-4-neon",
    "gemini-4-carbon",
    "gemini-4-hydrogen",
)
DEFAULT_URBANDRAW_TEXT_MODEL = "deepseek-flash"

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
        if env_model in URBANDRAW_TEXT_MODELS:
            return env_model
        return DEFAULT_URBANDRAW_TEXT_MODEL

    legacy_defaults = ("deepseek-v4-pro", "deepseek-v4-flash")
    if env_model in URBANDRAW_TEXT_MODELS:
        env_model = ""
    if env_model and model in legacy_defaults:
        if "api.deepseek.com" in str(api_url or "").lower() and env_model in legacy_defaults:
            return "deepseek-chat"
        return env_model
    if "api.deepseek.com" in str(api_url or "").lower() and model in legacy_defaults:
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
