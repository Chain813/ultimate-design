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
from src.engines.gemini_image_engine import (
    get_configured_gemini_api_key,
    is_urban_draw_relay,
)

load_dotenv()
from src.utils.runtime_flags import is_demo_mode

logger = logging.getLogger("ultimateDESIGN")

URBANDRAW_LLM_ENDPOINT = "https://draw.239020.xyz/v1/chat/completions"
URBANDRAW_TEXT_MODELS: tuple[str, ...] = (
    "deepseek-flash",
    "gemini-4-hydrogen",
    "gemini-4-neon",
    "gemini-4-carbon",
)
DEFAULT_URBANDRAW_TEXT_MODEL = "deepseek-flash"

_LLM_DEVICE_TOKEN_PROVIDER: Callable[[str], str] | None = None


def register_urban_draw_llm_token_provider(provider: Callable[[str], str] | None) -> None:
    """Register an in-memory host-scoped UrbanDraw device token provider for keyless LLM calls."""
    global _LLM_DEVICE_TOKEN_PROVIDER
    _LLM_DEVICE_TOKEN_PROVIDER = provider

# ═══════════════════════════════════════════
# Demo-mode canned responses
# ═══════════════════════════════════════════

_DEMO_RESPONSES = {
    "老王": (
        "【思考过程】作为在片区居住了几十年的老居民代表，我首先关心的是更新改造是否会影响我们日常买菜、接送孩子、邻里交往与生活便利。"
        "其次我担心施工期间的噪声、粉尘与封闭施工，毕竟社区老少群体较多。最后我关心民生基础设施是否真正落地，不能让居民切身利益受损。\n\n"
        "【正式回复】我觉得改造是好事，但必须先把老百姓的生活日常安置妥当。片区原有的生态大树和邻里情感记忆一定要保留。"
        "另外，不能只顾着搞高大上的商业消费，我们最迫切需要的是便民菜市、适老无障碍健身步道、社区口袋公园这些实实在在的配套。"
        "施工方案应当分期分段推进，绝不能搞一刀切全封闭，保障老百姓的正常出行与日照采光。"
    ),
    "赵总": (
        "【思考过程】从商业与产业投资运营的角度分析，该地段具备良好的场景营造与人流集聚潜力。"
        "核心是算清经济账：平衡容积率与资本回报周期、首层商业坪效、业态客群黏性以及长期资产运营的可持续性。"
        "关键是要找到文化赋能、场景创新与商业变现的最佳契合点。\n\n"
        "【正式回复】这个项目的核心价值在于业态重塑与文商旅居多元融合。建议首层优先打造沿街活力商业、特色主理人文创与轻餐饮，"
        "提升综合坪效；二层及以上结合存量空间打造创客工坊、主理人工作室或特色体验空间。"
        "同时需要适度的规划指标弹性与开发强度支撑，缩短投资回收期，通过市场化可持续运营激发片区自生造血能力。"
    ),
    "李工": (
        "【思考过程】根据国土空间规划、城市设计导则及法定控规要求，本区域必须严格统筹历史文脉保护、限高红线与公共利益底线。"
        "需要在保护传承与活力复兴之间寻求科学平衡，确保天际线舒缓、视线走廊通透，同时满足改善民生与公共空间均等化的刚性要求。\n\n"
        "【正式回复】从城乡规划与城市设计专业角度，我建议采取'微介入、精细针灸、存量提质'的更新策略。"
        "第一，严格执行分级建筑限高与关键视线走廊保护，守护城市特色天际线与文脉骨架。"
        "第二，坚持分类施策，对具有风貌与历史价值的建筑原真性修缮活化，对普通建筑实施渐进式立面整治与节能改造。"
        "第三，织补口袋公园与慢行微循环，提升公共空间生态韧性，商业功能开发必须严格服从法定规划控制红线。"
    ),
}

_DEFAULT_DEMO = (
    "【思考过程】综合分析各方诉求，需要在历史保护、商业可行性和民生改善之间寻找平衡。\n\n"
    "【正式回复】建议采取渐进式更新策略，优先改善基础设施和公共空间，"
    "在保护历史风貌的前提下适度引入商业功能，确保居民利益不受损害。"
)


def _select_demo_response(system_prompt: str) -> str:
    for key, resp in _DEMO_RESPONSES.items():
        if key in system_prompt:
            return resp
    if any(k in system_prompt for k in ("居民代表", "原住居民", "使用者代表")):
        return _DEMO_RESPONSES["老王"]
    if any(k in system_prompt for k in ("投资开发", "文旅运营", "运营商代表", "商业投资")):
        return _DEMO_RESPONSES["赵总"]
    if any(k in system_prompt for k in ("规划师代表", "法定规划监督", "法定义务人", "规划协调方")):
        return _DEMO_RESPONSES["李工"]
    return _DEFAULT_DEMO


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


def _should_use_demo_shortcut() -> bool:
    import sys

    return is_demo_mode() or "pytest" in sys.modules


def call_llm_engine(prompt: str, system_prompt: str = "你是一位专业的城市规划专家。",
                    model: str = "deepseek-v4-pro", history: list | None = None) -> str:
    """Call DeepSeek API (non-streaming). Raises LLMNotConfiguredError when no key is configured."""
    if _should_use_demo_shortcut():
        return _select_demo_response(system_prompt)

    if not is_llm_configured():
        raise LLMNotConfiguredError("未配置 DEEPSEEK_API_KEY，请在“系统设置”或 .env 中配置个人 API Key。")

    t0 = time.time()
    # RAG augmentation -- graceful degradation on failure
    try:
        system_prompt = _augment_with_rag(prompt, system_prompt)
    except Exception:
        logger.warning("RAG augmentation failed, proceeding without policy context", exc_info=True)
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

    messages = [{"role": "system", "content": system_prompt}]
    if history:
        messages.extend(history)
    messages.append({"role": "user", "content": prompt})

    resolved_model = _resolve_api_model(url, model)
    payload = {
        "model": resolved_model,
        "messages": messages,
        "stream": False,
    }

    max_attempts = 3
    res_text = ""
    for attempt in range(max_attempts):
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
                backoff = min(2 ** attempt, 16)
                logger.warning("LLM server error %d, retry %d/%d in %ds",
                               response.status_code, attempt + 1, max_attempts, backoff)
                time.sleep(backoff)
                continue
            break  # Client errors (4xx) are not retryable
        except requests.exceptions.ConnectionError:
            backoff = min(2 ** attempt, 16)
            logger.warning("DeepSeek connection failed, retry %d/%d in %ds",
                           attempt + 1, max_attempts, backoff)
            time.sleep(backoff)
        except requests.exceptions.Timeout:
            logger.warning("DeepSeek request timed out after %ds", timeout_val)
            res_text = f"DeepSeek API \u8bf7\u6c42\u8d85\u65f6\uff08{timeout_val}s\uff09\uff0c\u8bf7\u7a0d\u540e\u91cd\u8bd5\u6216\u589e\u5927 config.yaml \u4e2d\u7684 timeout\u3002"
            break
        except Exception as e:
            logger.warning("DeepSeek call failed", exc_info=True)
            res_text = f"\u65e0\u6cd5\u8fde\u63a5\u5230 DeepSeek API: {e}"
            break

    if not res_text:
        res_text = "\u65e0\u6cd5\u8fde\u63a5\u5230 DeepSeek API\uff0c\u8bf7\u68c0\u67e5\u7f51\u7edc\u6216\u4ee3\u7406\u8bbe\u7f6e\u3002"

    latency = time.time() - t0
    logger.info("LLM call completed: model=%s latency=%.1fs response_len=%d", model, latency, len(res_text))
    from src.utils.llm_monitor import log_llm_call
    log_llm_call(model, system_prompt, prompt, res_text, latency)
    return res_text


def call_llm_engine_stream(prompt: str, system_prompt: str = "你是一位专业的城市规划专家。",
                           model: str = "deepseek-v4-pro", history: list | None = None):
    """Call DeepSeek API (streaming generator). Raises LLMNotConfiguredError when no key is configured."""
    if _should_use_demo_shortcut():
        text = _select_demo_response(system_prompt)

        def _demo_gen():
            accumulated = ""
            for char in text:
                accumulated += char
                yield char
                time.sleep(0.003)
            from src.utils.llm_monitor import log_llm_call
            log_llm_call(model, system_prompt, prompt, accumulated, len(text) * 0.02)

        return _demo_gen()

    if not is_llm_configured():
        raise LLMNotConfiguredError("未配置 DEEPSEEK_API_KEY，请在“系统设置”或 .env 中配置个人 API Key。")

    t0 = time.time()
    # RAG augmentation -- graceful degradation on failure
    try:
        system_prompt = _augment_with_rag(prompt, system_prompt)
    except Exception:
        logger.warning("RAG augmentation failed in stream mode, proceeding without policy context", exc_info=True)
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

    resolved_model = _resolve_api_model(url, model)
    payload = {
        "model": resolved_model,
        "messages": messages,
        "stream": True,
    }

    def _stream_gen():
        accumulated = ""
        try:
            response = requests.post(url, headers=headers, json=payload, timeout=(10, timeout_val), stream=True)
            if response.status_code == 200:
                for line in response.iter_lines():
                    if line:
                        decoded_line = line.decode('utf-8')
                        if decoded_line.startswith("data: "):
                            data_str = decoded_line[6:]
                            if data_str == "[DONE]":
                                break
                            try:
                                chunk = _json.loads(data_str)
                                choices = chunk.get("choices") or []
                                token = choices[0].get("delta", {}).get("content", "") if choices else ""
                                if token:
                                    accumulated += token
                                    yield token
                            except _json.JSONDecodeError:
                                continue
                        elif decoded_line.startswith("{"):
                            # Ollama native /api/chat NDJSON stream fallback
                            try:
                                chunk = _json.loads(decoded_line)
                                token = chunk.get("message", {}).get("content", "")
                                if token:
                                    accumulated += token
                                    yield token
                                if chunk.get("done"):
                                    break
                            except _json.JSONDecodeError:
                                continue
            elif relay_mode and response.status_code == 402:
                msg = _extract_relay_error_message(response)
                err = f"【UrbanDraw 余额不足】{msg or '请先前往充值后再试。'}"
                accumulated = err
                yield err
            elif relay_mode:
                msg = _extract_relay_error_message(response)
                err = f"LLM 引擎异常: UrbanDraw HTTP {response.status_code} - {msg}"
                accumulated = err
                yield err
            else:
                err = f"DeepSeek 报错: {response.status_code} - {response.text}"
                accumulated = err
                yield err
        except requests.exceptions.ConnectionError:
            err = "无法连接到 DeepSeek API，请检查网络或代理设置。"
            accumulated = err
            yield err
        except Exception as e:
            logger.warning("DeepSeek stream call failed", exc_info=True)
            err = f"LLM 引擎异常: {e!s}"
            accumulated = err
            yield err

        latency = time.time() - t0
        from src.utils.llm_monitor import log_llm_call
        log_llm_call(model, system_prompt, prompt, accumulated, latency)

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
