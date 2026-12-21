"""Real-time prompt translation helper (Chinese / CJK -> English) for image & video engines.

Zero preset templates, zero extra dependencies:
1. Reuses configured text LLM (`DEEPSEEK_API_KEY` / custom `LLM_API_URL` / local Ollama) when available.
2. Otherwise uses `gemini-helium` (`thinkingLevel: LOW`, with legacy `gemini-4-hydrogen` alias compatibility) and automatic 404 fallback to `gemini-3.5-flash-lite` (`MINIMAL`).
3. Never blocks generation: on timeout, missing credentials, or error, returns the original prompt cleanly.
"""

from __future__ import annotations

import logging
import os
import re
from typing import Any

import requests

from src.config.user_settings import DEFAULT_SETTINGS, get_effective_setting
from src.engines.gemini_image_engine import (
    _extract_api_error_detail,
    get_configured_gemini_api_key,
    is_urban_draw_relay,
    normalize_gemini_root_url,
)
from src.engines.llm_engine import _normalize_chat_endpoint, is_local_ollama_endpoint

logger = logging.getLogger("ultimateDESIGN.engines.prompt_translator")

_NON_LATIN_RE = re.compile(r"[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]")
_DEFAULT_GEMINI_TRANSLATE_MODEL = "gemini-helium"
_GEMINI_TRANSLATE_MODEL_ALIASES: dict[str, str] = {
    "gemini-4-hydrogen": "gemini-helium",
}
_GEMINI_TRANSLATE_MODELS: tuple[tuple[str, str | None], ...] = (
    ("gemini-helium", "LOW"),
    ("gemini-3.5-flash-lite", "MINIMAL"),
    ("gemini-flash-lite-latest", None),
    ("gemini-2.5-flash", None),
)


def needs_english_translation(text: str | None) -> bool:
    """Return True when the prompt contains CJK characters that benefit from English translation."""
    return bool(text and _NON_LATIN_RE.search(text))


def _clean_translated_output(raw: str) -> str:
    cleaned = (raw or "").strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ('"', "'", "`"):
        cleaned = cleaned[1:-1].strip()
    if cleaned.startswith("```"):
        lines = [line for line in cleaned.splitlines() if not line.strip().startswith("```")]
        cleaned = "\n".join(lines).strip()
    return cleaned


def _system_prompt(media_type: str) -> str:
    target = "video generation" if media_type == "video" else "image generation"
    return (
        f"You are a precise translator for urban planning and architectural {target} prompts.\n"
        "Rules:\n"
        "1. Translate faithfully into concise, natural English using accurate architectural, urban planning, lighting, camera, and audio terminology.\n"
        "2. Preserve verbatim in original Chinese (in double quotes) any text meant to appear visibly inside the scene, such as shop signs, plaques, street signs, labels, or diagram titles (e.g., 写有“老茶馆”的招牌 -> a signboard reading \"老茶馆\").\n"
        "3. Preserve all spatial relationships, materials, perspectives, and negative constraints verbatim. Do not expand, invent unmentioned details, or add quality buzzwords (such as 8k, masterpiece, cinematic).\n"
        "4. Return ONLY the single translated English prompt with no prefixes, explanations, markdown fences, or alternatives."
    )


def _translate_via_configured_llm(prompt: str, media_type: str, timeout: float) -> str | None:
    api_key = (
        os.environ.get("DEEPSEEK_API_KEY", "").strip()
        or str(get_effective_setting("DEEPSEEK_API_KEY", "") or "").strip()
    )
    if api_key.upper().startswith("YOUR_") or "****" in api_key:
        api_key = ""

    raw_url = (
        os.environ.get("LLM_API_URL", "").strip()
        or str(get_effective_setting("LLM_API_URL", DEFAULT_SETTINGS["LLM_API_URL"]) or "").strip()
    )
    local_ollama = is_local_ollama_endpoint(raw_url)
    if not api_key and not local_ollama:
        return None

    endpoint = _normalize_chat_endpoint(raw_url)
    model = (
        os.environ.get("UD_LLM_MODEL", "").strip()
        or str(get_effective_setting("LLM_MODEL", "") or "").strip()
        or ("qwen2.5:7b" if local_ollama else "deepseek-chat")
    )
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    payload = {
        "model": model,
        "temperature": 0.1,
        "max_tokens": 1024,
        "messages": [
            {"role": "system", "content": _system_prompt(media_type)},
            {"role": "user", "content": prompt},
        ],
    }
    resp = requests.post(endpoint, headers=headers, json=payload, timeout=timeout)
    if resp.status_code != 200:
        raise RuntimeError(f"LLM translate HTTP {resp.status_code}")
    data = resp.json()
    choices = data.get("choices")
    if isinstance(choices, list) and choices:
        msg = choices[0].get("message") if isinstance(choices[0], dict) else None
        content = msg.get("content") if isinstance(msg, dict) else ""
        cleaned = _clean_translated_output(str(content or ""))
        if cleaned:
            return cleaned
    return None


def _translate_via_gemini(prompt: str, media_type: str, timeout: float) -> str | None:
    api_key = get_configured_gemini_api_key()
    if not api_key:
        return None
    root_url = normalize_gemini_root_url(
        get_effective_setting("GEMINI_API_BASE_URL", DEFAULT_SETTINGS["GEMINI_API_BASE_URL"])
    )
    if is_urban_draw_relay(root_url, api_key):
        raise RuntimeError("当前云端生图站暂不提供文本翻译接口，已保留原文直出（配置 DeepSeek 或本地 Ollama 后可自动英译）")
    headers = {
        "x-goog-api-key": api_key,
        "Content-Type": "application/json",
    }
    last_error = ""
    for model_id, thinking_level in _GEMINI_TRANSLATE_MODELS:
        gen_cfg: dict[str, Any] = {"temperature": 0.1, "maxOutputTokens": 2048}
        if thinking_level:
            gen_cfg["thinkingConfig"] = {"thinkingLevel": thinking_level}
        payload = {
            "systemInstruction": {"parts": [{"text": _system_prompt(media_type)}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": gen_cfg,
        }
        url = f"{root_url}/v1beta/models/{model_id}:generateContent"
        resp = requests.post(url, headers=headers, json=payload, timeout=timeout)
        if resp.status_code == 400 and thinking_level:
            # Compatibility retry for third-party relays that do not accept thinkingConfig
            fallback_payload = {
                **payload,
                "generationConfig": {"temperature": 0.1, "maxOutputTokens": 2048},
            }
            resp = requests.post(url, headers=headers, json=fallback_payload, timeout=timeout)
        if resp.status_code == 200:
            data = resp.json()
            candidates = data.get("candidates")
            if isinstance(candidates, list) and candidates:
                parts = ((candidates[0] or {}).get("content") or {}).get("parts") or []
                texts = [
                    str(p.get("text", "")).strip()
                    for p in parts
                    if isinstance(p, dict) and p.get("text") and not p.get("thought")
                ]
                cleaned = _clean_translated_output("\n".join(texts))
                if cleaned:
                    return cleaned
            return None
        detail = _extract_api_error_detail(resp).strip()[:160]
        err_msg = f"Gemini translate HTTP {resp.status_code}" + (f": {detail}" if detail else "")
        if resp.status_code == 404:
            last_error = err_msg
            continue
        raise RuntimeError(err_msg)
    if last_error:
        raise RuntimeError(last_error)
    return None


def translate_prompt_to_english(
    prompt: str,
    *,
    media_type: str = "image",
    timeout: float = 12.0,
) -> dict[str, Any]:
    """Translate a prompt to English when it contains CJK text; fall back cleanly on failure."""
    original = (prompt or "").strip()
    if not original or not needs_english_translation(original):
        return {
            "translated": False,
            "original": original,
            "english": original,
            "provider": "passthrough",
            "warning": "",
        }

    warnings: list[str] = []
    try:
        llm_out = _translate_via_configured_llm(original, media_type, timeout=timeout)
        if llm_out:
            return {
                "translated": True,
                "original": original,
                "english": llm_out,
                "provider": "llm",
                "warning": "",
            }
    except Exception as exc:
        logger.debug("LLM prompt translation fallback: %s", exc)
        warnings.append(str(exc))

    try:
        gem_out = _translate_via_gemini(original, media_type, timeout=timeout)
        if gem_out:
            return {
                "translated": True,
                "original": original,
                "english": gem_out,
                "provider": "gemini",
                "warning": "",
            }
    except Exception as exc:
        logger.debug("Gemini prompt translation fallback: %s", exc)
        warnings.append(str(exc))

    return {
        "translated": False,
        "original": original,
        "english": original,
        "provider": "fallback",
        "warning": warnings[-1] if warnings else "未检测到可用翻译模型，已保留原文发送",
    }
