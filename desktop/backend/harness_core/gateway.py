"""Unified Multi-Model Structured LLM Gateway for UltimateDESIGN Harness L4.

Supports:
- `deepseek`: direct `api.deepseek.com` via `_deepseek_profile()`
- `urbandraw_relay`: UrbanDraw authenticated device session via `RelayProvider` / `urban_draw`
- `ollama_local`: strictly loopback `127.0.0.1:11434` / `::1:11434` `/api/chat` with `format="json"`
  (zero external consent needed when strictly local, while still enforcing `CourseTemplateStore` policy)
- `auto`: policy-aware resolution across active course template (`allowed_ai_modes`) + user settings

Guarantees:
- Bounded 1-retry format/JSON repair (`max_format_retries=1`) on malformed replies.
- Catches all `OSError` / `TimeoutError` / `http.client.HTTPException` / `UnicodeError` -> typed `ContractError`.
- Uses `http.client.HTTPSConnection` / `http.client.HTTPConnection` with positional `conn.request(...)`
  arguments so existing mock tests patching `http.client.HTTPSConnection` stay 100% compatible.
- Persists every call's real token usage, CNY cost, latency, and status into `llm_usage_ledger`
  inside `<project_dir>/harness-proposals.duckdb` and emits structured JSON logs via
  `logging.getLogger("ultimateDESIGN.harness")`.
"""
from __future__ import annotations

import http.client
import json
import logging
import os
from pathlib import Path
import re
from time import perf_counter
from typing import Any, Callable
from urllib.parse import urlsplit
from uuid import uuid4

from desktop.backend.harness_core.observability import (
    UsageLedgerStore,
    emit_structured_log,
    estimate_llm_cost_cny,
)
from desktop.backend.harness_r0.contracts import (
    ContractError,
    MAX_REPLY_BYTES,
    canonical,
    strict_json,
)
from desktop.backend.harness_r0.provider import (
    ConfiguredProvider,
    DeepSeekProvider,
    RelayProvider,
    _DEEPSEEK_PATH,
    _RELAY_HOSTS,
    _RELAY_MODELS,
    _configured_profile,
    _deepseek_profile,
)
from desktop.backend.harness_sp1.store import StoreError
from src.engines.llm_engine import normalize_text_model_thinking_effort

PROVIDER_MODES = ("auto", "deepseek", "urbandraw_relay", "ollama_local")
AGENT_PROVIDER_MODES = ("auto", "gemini_direct", "urbandraw_relay", "deepseek", "custom_openai")
DEFAULT_GEMINI_AGENT_MODEL = "gemini-helium"
GEMINI_AGENT_MODELS = (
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
)
GEMINI_MODEL_ALIASES: dict[str, str] = {
    "gemini-4-hydrogen": "gemini-helium",
    "gemini-2.5-pro": "gemini-3.8-flash",
    "gemini-3.7-flash": "gemini-3.8-flash",
    "gemini-3.5-flash": "gemini-3.6-flash",
    "gemini-2.5-flash": "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite-preview": "gemini-3.1-flash-lite",
}
VISION_CAPABLE_MODELS = frozenset(GEMINI_AGENT_MODELS)
_GEMINI_PLACEHOLDERS = frozenset({
    "",
    "YOUR_GEMINI_API_KEY",
    "your_gemini_api_key",
    "PLACEHOLDER",
    "sk-placeholder",
})
_LOCAL_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
_CHARGE_RE = re.compile(r"^\d{1,8}(?:\.\d{1,6})?$")
_DEFAULT_OLLAMA_MODEL = "qwen2.5:7b"
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

# Error codes that represent malformed JSON/format and are eligible for bounded 1-retry repair
_FORMAT_RETRYABLE_CODES = frozenset({
    "INVALID_JSON",
    "INVALID_SCHEMA",
    "DUPLICATE_KEY",
    "INVALID_NUMBER",
    "INVALID_REPLY_SIZE",
    "DEEPSEEK_INVALID_MASSING_SCHEMA",
})


def _resolve_ledger_target(
    project_id: str | None,
    folder: Path | str | None,
) -> tuple[Path | None, str | None]:
    """Resolve optional persistence directory without initializing heavy singletons or mutating workspace.duckdb."""
    clean_pid = str(project_id).strip() if project_id else None
    if folder is not None:
        return Path(folder), (clean_pid or "default_project")

    try:
        from desktop.backend.harness_r0 import scope as r0_scope
        from src.core import runtime_adapter, spatial_engine_v2 as spatial_mod

        engine = spatial_mod._ENGINE_SINGLETON
        if engine is None and getattr(r0_scope, "get_spatial_engine_v2", None) is not spatial_mod.get_spatial_engine_v2:
            engine = r0_scope.get_spatial_engine_v2()
        if engine is not None:
            pid = clean_pid or runtime_adapter.get_active_project_id()
            if pid:
                candidate = Path(engine.projects_root) / str(pid)
                if candidate.is_dir():
                    return candidate, str(pid)
    except Exception:
        pass

    return None, clean_pid


def _get_active_course_policy(
    folder: Path | None,
    project_id: str | None,
) -> tuple[dict[str, Any] | None, list[str] | None]:
    """Read active Teacher Course Brief Template policy if present (never mutates DB if absent)."""
    if folder is None or not project_id:
        return None, None
    try:
        from desktop.backend.harness_s5.course_templates import CourseTemplateStore

        rec = CourseTemplateStore(folder, project_id).get_template()
        if rec is None:
            return None, None
        tpl = rec.get("template") or {}
        modes = [str(m) for m in (tpl.get("allowed_ai_modes") or []) if str(m).strip()]
        return tpl, modes or None
    except Exception:
        return None, None


def _ollama_profile() -> tuple[str, int, str]:
    """Resolve strictly loopback Ollama host, port (11434), and local-only model name."""
    try:
        host, model = ConfiguredProvider._settings()
        return host, 11434, model
    except ContractError:
        pass

    from src.config.user_settings import _load_raw_user_settings

    saved = _load_raw_user_settings()
    raw_url = (
        os.getenv("OLLAMA_URL")
        or str(saved.get("OLLAMA_URL") or "").strip()
        or "http://127.0.0.1:11434"
    )
    parsed = urlsplit(raw_url.strip())
    netloc = parsed.netloc.lower()
    if (
        parsed.scheme != "http"
        or netloc not in ("localhost:11434", "127.0.0.1:11434", "[::1]:11434")
        or parsed.query
        or parsed.fragment
        or parsed.path.rstrip("/") not in ("", "/api/chat", "/v1", "/v1/chat/completions")
    ):
        raise ContractError("LOCAL_ONLY")
    host = "::1" if parsed.hostname == "::1" else "127.0.0.1"

    model = (
        os.getenv("UD_OLLAMA_MODEL")
        or os.getenv("UD_LLM_MODEL")
        or os.getenv("LLM_MODEL")
        or str(saved.get("LLM_MODEL") or "").strip()
        or _DEFAULT_OLLAMA_MODEL
    ).strip()
    if (
        not _LOCAL_MODEL_RE.fullmatch(model)
        or ".." in model
        or "cloud" in model.lower()
        or "://" in model
    ):
        raise ContractError("LOCAL_MODEL_REQUIRED")
    return host, 11434, model


def _ollama_is_explicitly_configured() -> bool:
    if ConfiguredProvider.is_configured():
        return True
    if os.getenv("UD_OLLAMA_MODEL"):
        try:
            _ollama_profile()
            return True
        except ContractError:
            return False
    return False


def _relay_profile() -> tuple[str, str, str]:
    """Resolve UrbanDraw relay host, model, and active device token without accepting client credentials."""
    from desktop.backend.routers import urban_draw

    host: str | None = None
    model: str | None = None
    try:
        r_host, r_model, _epoch = RelayProvider._profile()
        host, model = r_host, r_model
    except ContractError:
        # Fallback: if an UrbanDraw device session is active in memory, allow explicit urbandraw_relay mode
        with urban_draw._SESSION_LOCK:
            sess = urban_draw.get_urban_draw_session()
            connected = bool(sess.get("connected"))
            api_origin = str(sess.get("api_origin") or urban_draw.TRUSTED_API_ORIGIN)
        if connected:
            parsed = urlsplit(api_origin)
            cand_host = (parsed.hostname or "").lower()
            if parsed.scheme == "https" and cand_host in _RELAY_HOSTS:
                host = cand_host
                cand_model = (os.getenv("UD_RELAY_MODEL") or os.getenv("UD_LLM_MODEL") or "deepseek-flash").strip()
                model = cand_model if cand_model in _RELAY_MODELS else "deepseek-flash"

    if not host or not model:
        raise ContractError("RELAY_NOT_CONFIGURED")

    with urban_draw._SESSION_LOCK:
        token = urban_draw.get_active_urban_draw_device_token("https://" + host)
    if not token:
        raise ContractError("RELAY_NOT_CONFIGURED")
    return host, model, token


def _relay_is_configured() -> bool:
    try:
        _relay_profile()
        return True
    except (ContractError, ImportError, OSError, ValueError):
        return False


def _deepseek_is_configured() -> bool:
    return DeepSeekProvider.is_configured()


def resolve_provider(
    provider_mode: str = "auto",
    *,
    folder: Path | str | None = None,
    project_id: str | None = None,
) -> tuple[str, dict[str, Any] | None]:
    """Resolve concrete provider (`deepseek` | `urbandraw_relay` | `ollama_local`) enforcing course policy.

    Raises:
        StoreError("COURSE_POLICY_VIOLATION", 403) when active course template forbids the mode.
        ContractError("INVALID_PROVIDER_MODE" | "NO_LLM_PROVIDER_CONFIGURED") on invalid/missing config.
    """
    mode = str(provider_mode or "auto").strip().lower()
    if mode not in PROVIDER_MODES:
        raise ContractError("INVALID_PROVIDER_MODE")

    resolved_folder, resolved_pid = _resolve_ledger_target(project_id, folder)
    tpl, allowed_modes = _get_active_course_policy(resolved_folder, resolved_pid)

    allow_local = allowed_modes is None or ("local_only" in allowed_modes)
    allow_remote = allowed_modes is None or ("deepseek_redacted" in allowed_modes)

    # Hard manual_only lock blocks ALL AI modes with HTTP 403 COURSE_POLICY_VIOLATION
    if allowed_modes is not None and not allow_local and not allow_remote:
        raise StoreError("COURSE_POLICY_VIOLATION", 403)

    if mode == "ollama_local":
        if not allow_local:
            raise StoreError("COURSE_POLICY_VIOLATION", 403)
        return "ollama_local", tpl

    if mode in ("deepseek", "urbandraw_relay"):
        if not allow_remote:
            raise StoreError("COURSE_POLICY_VIOLATION", 403)
        return mode, tpl

    # mode == "auto": honor course policy first, then inspect user settings
    if not allow_remote and allow_local:
        return "ollama_local", tpl

    # Inspect configured endpoint URL preference when both or remote allowed
    preferred_url = ""
    try:
        url, _mdl = _configured_profile()
        preferred_url = f"{url.scheme}://{url.netloc}".lower()
    except (ContractError, ValueError, OSError, ImportError):
        preferred_url = ""

    if allow_remote:
        if any(h in preferred_url for h in _RELAY_HOSTS) and _relay_is_configured():
            return "urbandraw_relay", tpl
    if allow_local:
        if ("127.0.0.1:11434" in preferred_url or "localhost:11434" in preferred_url or "[::1]:11434" in preferred_url) and ConfiguredProvider.is_configured():
            return "ollama_local", tpl
    if allow_remote:
        if _deepseek_is_configured():
            return "deepseek", tpl
        if _relay_is_configured():
            return "urbandraw_relay", tpl
    if allow_local:
        if _ollama_is_explicitly_configured():
            return "ollama_local", tpl
        try:
            _ollama_profile()
            return "ollama_local", tpl
        except ContractError:
            pass

    raise ContractError("NO_LLM_PROVIDER_CONFIGURED")


def list_available_providers(
    folder: Path | str | None = None,
    project_id: str | None = None,
) -> dict[str, Any]:
    """Inspect available providers, active course policy modes, and `auto` resolution status."""
    resolved_folder, resolved_pid = _resolve_ledger_target(project_id, folder)
    tpl, allowed_modes = _get_active_course_policy(resolved_folder, resolved_pid)
    effective_modes = allowed_modes if allowed_modes is not None else ["manual_only", "local_only", "deepseek_redacted"]
    allow_local = allowed_modes is None or ("local_only" in allowed_modes)
    allow_remote = allowed_modes is None or ("deepseek_redacted" in allowed_modes)

    ds_model = DeepSeekProvider.configured_model()
    relay_model: str | None = None
    try:
        relay_model = _relay_profile()[1]
    except Exception:
        relay_model = None
    ollama_model: str | None = None
    ollama_configured = False
    try:
        _h, _p, ollama_model = _ollama_profile()
        ollama_configured = _ollama_is_explicitly_configured()
    except Exception:
        ollama_model = None
        ollama_configured = False

    auto_provider: str | None = None
    auto_blocked_reason: str | None = None
    try:
        auto_provider, _ = resolve_provider("auto", folder=resolved_folder, project_id=resolved_pid)
    except StoreError as exc:
        auto_blocked_reason = exc.code
    except ContractError as exc:
        auto_blocked_reason = exc.code

    providers = [
        {
            "provider": "deepseek",
            "label": "DeepSeek 直连（脱敏别名摘要）",
            "configured": ds_model is not None,
            "model": ds_model or "deepseek-chat",
            "requires_outbound_consent": True,
            "allowed_by_course_policy": allow_remote,
            "local_only": False,
        },
        {
            "provider": "urbandraw_relay",
            "label": "UrbanDraw 校园网云端通道",
            "configured": relay_model is not None,
            "model": relay_model,
            "requires_outbound_consent": True,
            "allowed_by_course_policy": allow_remote,
            "local_only": False,
        },
        {
            "provider": "ollama_local",
            "label": "本地 Ollama 闭环模型（零出网）",
            "configured": ollama_configured,
            "model": ollama_model or _DEFAULT_OLLAMA_MODEL,
            "requires_outbound_consent": False,
            "allowed_by_course_policy": allow_local,
            "local_only": True,
        },
    ]

    return {
        "project_id": resolved_pid,
        "course_template_id": tpl.get("template_id") if isinstance(tpl, dict) else None,
        "course_policy_active": tpl is not None,
        "allowed_ai_modes": effective_modes,
        "auto_resolved_provider": auto_provider,
        "auto_blocked_reason": auto_blocked_reason,
        "providers": providers,
    }


def _http_post_json(
    *,
    scheme: str,
    host: str,
    port: int,
    path: str,
    payload: dict[str, Any],
    headers: dict[str, str],
    timeout: int,
    status_map: dict[int, str],
    default_error: str,
) -> tuple[dict[str, Any], float | None]:
    """Execute one bounded HTTP/HTTPS JSON POST and wrap ALL transport errors into ContractError."""
    conn_cls = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
    conn = conn_cls(host, port, timeout=timeout)
    try:
        raw_body = canonical(payload).encode("utf-8")
        conn.request("POST", path, raw_body, headers)
        resp = conn.getresponse()
        if resp.status != 200:
            raise ContractError(status_map.get(resp.status, default_error))
        raw_bytes = resp.read(MAX_REPLY_BYTES + 1)
        if not isinstance(raw_bytes, (bytes, bytearray)):
            raise ContractError(default_error)
        body = strict_json(raw_bytes.decode("utf-8"))
        charged_cny: float | None = None
        if hasattr(resp, "getheader"):
            hdr = resp.getheader("X-UD-Charged-Yuan")
            if isinstance(hdr, str) and _CHARGE_RE.fullmatch(hdr.strip()):
                charged_cny = float(hdr.strip())
        return body, charged_cny
    except ContractError:
        raise
    except TimeoutError:
        raise ContractError("PROVIDER_TIMEOUT") from None
    except (OSError, http.client.HTTPException, UnicodeError):
        raise ContractError("PROVIDER_UNAVAILABLE") from None
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _dispatch_once(
    provider: str,
    *,
    messages: list[dict[str, str]],
    max_tokens: int,
    timeout: int,
) -> tuple[str, str, dict[str, int | None] | None, float | None]:
    """Dispatch a single provider request and return `(model, content_str, usage_dict, explicit_charge_cny)`."""
    from src.utils.provider_usage import parse_provider_usage

    if provider == "deepseek":
        host, model, key = _deepseek_profile()
        req_body = {
            "model": model,
            "stream": False,
            "temperature": 0,
            "max_tokens": int(max_tokens),
            "response_format": {"type": "json_object"},
            "messages": messages,
        }
        body, _ = _http_post_json(
            scheme="https",
            host=host,
            port=443,
            path=_DEEPSEEK_PATH,
            payload=req_body,
            headers={
                "Authorization": "Bearer " + key,
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            timeout=timeout,
            status_map={
                401: "DEEPSEEK_AUTH_ERROR",
                403: "DEEPSEEK_AUTH_ERROR",
                402: "DEEPSEEK_BALANCE_LOW",
                429: "DEEPSEEK_RATE_LIMITED",
            },
            default_error="DEEPSEEK_UNAVAILABLE",
        )
        choices = body.get("choices")
        if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
            raise ContractError("DEEPSEEK_INVALID_REPLY")
        content = (choices[0].get("message") or {}).get("content")
        if not isinstance(content, str):
            raise ContractError("DEEPSEEK_INVALID_REPLY")
        usage = parse_provider_usage(body)
        usage_dict = (
            {
                "input_tokens": usage.input_tokens,
                "output_tokens": usage.output_tokens,
                "cache_read_tokens": usage.cache_read_tokens,
                "total_tokens": usage.total_tokens,
            }
            if usage and not usage.invalid
            else None
        )
        return model, content, usage_dict, None

    if provider == "urbandraw_relay":
        host, model, token = _relay_profile()
        req_body: dict[str, Any] = {
            "model": model,
            "stream": False,
            "temperature": 0,
            "max_tokens": int(max_tokens),
            "response_format": {"type": "json_object"},
            "messages": messages,
        }
        body, charged_cny = _http_post_json(
            scheme="https",
            host=host,
            port=443,
            path="/v1/chat/completions",
            payload=req_body,
            headers={
                "Authorization": "Bearer " + token,
                "Idempotency-Key": "llm_" + uuid4().hex,
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            timeout=max(timeout, 90),
            status_map={
                401: "RELAY_LOGIN_REQUIRED",
                403: "RELAY_LOGIN_REQUIRED",
                402: "RELAY_BALANCE_LOW",
                429: "RELAY_RATE_LIMITED",
            },
            default_error="RELAY_UNAVAILABLE",
        )
        choices = body.get("choices")
        if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict) or body.get("error"):
            raise ContractError("RELAY_INVALID_REPLY")
        content = (choices[0].get("message") or {}).get("content")
        if not isinstance(content, str):
            raise ContractError("RELAY_INVALID_REPLY")
        usage = parse_provider_usage(body)
        usage_dict = (
            {
                "input_tokens": usage.input_tokens,
                "output_tokens": usage.output_tokens,
                "cache_read_tokens": usage.cache_read_tokens,
                "total_tokens": usage.total_tokens,
            }
            if usage and not usage.invalid
            else None
        )
        return model, content, usage_dict, charged_cny

    if provider == "ollama_local":
        host, port, model = _ollama_profile()
        req_body = {
            "model": model,
            "stream": False,
            "format": "json",
            "options": {"temperature": 0, "num_predict": int(max_tokens)},
            "messages": messages,
        }
        body, _ = _http_post_json(
            scheme="http",
            host=host,
            port=port,
            path="/api/chat",
            payload=req_body,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            timeout=max(timeout, 60),
            status_map={},
            default_error="LOCAL_PROVIDER_ERROR",
        )
        if body.get("remote_model") or body.get("remote_host"):
            raise ContractError("LOCAL_MODEL_REQUIRED")
        if body.get("error") or ("done" in body and body.get("done") is not True):
            raise ContractError("LOCAL_PROVIDER_ERROR")
        message = body.get("message")
        if not isinstance(message, dict) or not isinstance(message.get("content"), str) or message.get("tool_calls"):
            raise ContractError("LOCAL_PROVIDER_ERROR")
        usage = parse_provider_usage(body, native=True)
        usage_dict = (
            {
                "input_tokens": usage.input_tokens,
                "output_tokens": usage.output_tokens,
                "cache_read_tokens": usage.cache_read_tokens,
                "total_tokens": usage.total_tokens,
            }
            if usage and not usage.invalid
            else None
        )
        return model, message["content"], usage_dict, 0.0

    raise ContractError("INVALID_PROVIDER_MODE")


def _sum_usage(usages: list[dict[str, int | None] | None]) -> dict[str, int | None] | None:
    valid = [u for u in usages if isinstance(u, dict)]
    if not valid:
        return None

    def _agg(field: str) -> int | None:
        vals = [u.get(field) for u in valid if u.get(field) is not None]
        return sum(int(v) for v in vals) if vals else None

    inp = _agg("input_tokens")
    out = _agg("output_tokens")
    cache = _agg("cache_read_tokens")
    tot = _agg("total_tokens")
    if tot is None and inp is not None and out is not None:
        tot = inp + out
    return {
        "input_tokens": inp,
        "output_tokens": out,
        "cache_read_tokens": cache,
        "total_tokens": tot,
    }


def call_structured_llm(
    *,
    system_prompt: str,
    user_payload: Any,
    skill_id: str,
    project_id: str | None = None,
    folder: Path | str | None = None,
    provider_mode: str = "auto",
    opt_in: bool = False,
    public_data: bool = False,
    max_tokens: int = 360,
    validator: Callable[[dict[str, Any]], Any] | None = None,
    max_format_retries: int = 1,
    trace_id: str | None = None,
    timeout: int = 45,
) -> dict[str, Any]:
    """Unified multi-model structured JSON LLM gateway with course policy, 1-retry format repair, and cost ledger."""
    tid = str(trace_id or f"tr_{uuid4().hex[:12]}")
    cid = f"llm_{uuid4().hex[:12]}"
    resolved_folder, resolved_pid = _resolve_ledger_target(project_id, folder)
    started = perf_counter()

    def _record(
        *,
        provider: str,
        model: str | None,
        usage: dict[str, int | None] | None,
        status: str,
        error_code: str | None = None,
        explicit_charge_cny: float | None = None,
    ) -> float:
        latency_ms = max(0, int(round((perf_counter() - started) * 1000.0)))
        in_tok = usage.get("input_tokens") if isinstance(usage, dict) else None
        out_tok = usage.get("output_tokens") if isinstance(usage, dict) else None
        cache_tok = usage.get("cache_read_tokens") if isinstance(usage, dict) else None
        tot_tok = usage.get("total_tokens") if isinstance(usage, dict) else None
        cost_cny = estimate_llm_cost_cny(
            provider,
            model,
            in_tok,
            out_tok,
            cache_tok,
            explicit_charged_cny=explicit_charge_cny,
        )
        if resolved_folder is not None and resolved_pid:
            try:
                UsageLedgerStore(resolved_folder, resolved_pid).record_call(
                    call_id=cid,
                    trace_id=tid,
                    skill_id=skill_id,
                    provider=provider,
                    model=model,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    cache_read_tokens=cache_tok,
                    total_tokens=tot_tok,
                    estimated_cost_cny=cost_cny,
                    latency_ms=latency_ms,
                    status=status,
                    error_code=error_code,
                )
                return cost_cny
            except Exception:
                pass
        emit_structured_log(
            "llm_call",
            level=logging.INFO if status == "ok" else logging.WARNING,
            trace_id=tid,
            project_id=resolved_pid,
            skill_id=skill_id,
            call_id=cid,
            provider=provider,
            model=model,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cache_read_tokens=cache_tok,
            total_tokens=tot_tok,
            estimated_cost_cny=cost_cny,
            latency_ms=latency_ms,
            status=status,
            error_code=error_code,
        )
        return cost_cny

    # 1. Resolve provider & enforce active CourseTemplateStore policy
    try:
        provider, _tpl = resolve_provider(provider_mode, folder=resolved_folder, project_id=resolved_pid)
    except StoreError as exc:
        _record(provider=str(provider_mode), model=None, usage=None, status="blocked", error_code=exc.code)
        raise
    except ContractError as exc:
        _record(provider=str(provider_mode), model=None, usage=None, status="error", error_code=exc.code)
        raise

    # 2. Enforce outbound consent ONLY for external providers (strictly local Ollama needs zero external consent!)
    if provider != "ollama_local" and (opt_in is not True or public_data is not True):
        _record(provider=provider, model=None, usage=None, status="blocked", error_code="OUTBOUND_CONSENT_REQUIRED")
        raise ContractError("OUTBOUND_CONSENT_REQUIRED")

    # 3. Build canonical messages & execute with bounded format/JSON retry
    user_text = user_payload if isinstance(user_payload, str) else canonical(user_payload)
    base_messages = [
        {"role": "system", "content": str(system_prompt)},
        {"role": "user", "content": user_text},
    ]
    retries_cap = max(0, min(2, int(max_format_retries)))
    messages = list(base_messages)
    usages: list[dict[str, int | None] | None] = []
    charges: list[float] = []
    last_model: str | None = None
    retries_used = 0

    for attempt in range(retries_cap + 1):
        try:
            model, content, usage_dict, explicit_charge = _dispatch_once(
                provider,
                messages=messages,
                max_tokens=max_tokens,
                timeout=timeout,
            )
            last_model = model
            usages.append(usage_dict)
            if explicit_charge is not None:
                charges.append(explicit_charge)

            parsed = strict_json(content)
            validated = validator(parsed) if validator is not None else parsed

            agg_usage = _sum_usage(usages)
            explicit_total = round(sum(charges), 6) if charges else None
            cost_cny = _record(
                provider=provider,
                model=model,
                usage=agg_usage,
                status="ok",
                explicit_charge_cny=explicit_total,
            )
            latency_ms = max(0, int(round((perf_counter() - started) * 1000.0)))
            return {
                "call_id": cid,
                "trace_id": tid,
                "provider": provider,
                "model": model,
                "parsed": parsed,
                "validated": validated,
                "usage": agg_usage,
                "estimated_cost_cny": cost_cny,
                "latency_ms": latency_ms,
                "retries_used": retries_used,
            }
        except ContractError as exc:
            if exc.code in _FORMAT_RETRYABLE_CODES and attempt < retries_cap:
                retries_used += 1
                emit_structured_log(
                    "llm_format_retry",
                    level=logging.WARNING,
                    trace_id=tid,
                    project_id=resolved_pid,
                    skill_id=skill_id,
                    call_id=cid,
                    provider=provider,
                    model=last_model,
                    attempt=attempt + 1,
                    error_code=exc.code,
                )
                repair_msg = canonical({
                    "format_retry": True,
                    "error_code": exc.code,
                    "instruction": "上一次输出未能通过严格 JSON 校验，请严格只返回 1 个合法 JSON 对象，禁止 Markdown 围栏与多余说明。",
                })
                messages = [*base_messages, {"role": "user", "content": repair_msg}]
                continue
            agg_usage = _sum_usage(usages)
            explicit_total = round(sum(charges), 6) if charges else None
            _record(
                provider=provider,
                model=last_model,
                usage=agg_usage,
                status="error",
                error_code=exc.code,
                explicit_charge_cny=explicit_total,
            )
            raise

    raise ContractError("PROVIDER_UNAVAILABLE")


# ============================================================================
# Harness L5-A Native Tool-Calling & Multimodal Gateway (`call_tool_chat_turn`)
# ============================================================================


def normalize_agent_model(model: str | None) -> str | None:
    """Canonicalize model IDs, mapping legacy `gemini-4-hydrogen` -> `gemini-helium`."""
    if model is None:
        return None
    raw = str(model).strip()
    if not raw:
        return None
    if raw.startswith("models/"):
        raw = raw[len("models/"):]
    return GEMINI_MODEL_ALIASES.get(raw, raw)


def is_vision_capable_model(provider: str, model: str | None) -> bool:
    """Return True when `(provider, model)` accepts multimodal `image_url` content parts."""
    prov = str(provider or "").strip().lower()
    norm = normalize_agent_model(model)
    if prov == "deepseek":
        return False
    if prov == "gemini_direct":
        return norm is None or norm in VISION_CAPABLE_MODELS or norm.startswith("gemini-")
    if prov == "urbandraw_relay":
        target = norm or DEFAULT_GEMINI_AGENT_MODEL
        return target in VISION_CAPABLE_MODELS
    if prov == "custom_openai":
        return True
    return False


def _read_setting(key: str, default: str = "") -> str:
    env_val = os.getenv(key)
    if env_val is not None and str(env_val).strip():
        return str(env_val).strip()
    try:
        from src.config.user_settings import _load_raw_user_settings

        saved = _load_raw_user_settings()
        val = saved.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    except Exception:
        pass
    return default


def _gemini_direct_profile(requested_model: str | None = None) -> tuple[str, str, int, str, str, str]:
    """Resolve `(scheme, host, port, path, model, api_key)` for direct Gemini OpenAI-compatible chat."""
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key or api_key in _GEMINI_PLACEHOLDERS or api_key.upper().startswith("YOUR_"):
        try:
            from src.engines.gemini_image_engine import get_configured_gemini_api_key

            api_key = str(get_configured_gemini_api_key() or "").strip()
        except Exception:
            api_key = ""
    if not api_key or api_key in _GEMINI_PLACEHOLDERS or api_key.upper().startswith("YOUR_") or "****" in api_key:
        raise ContractError("GEMINI_NOT_CONFIGURED")

    raw_base = _read_setting("GEMINI_API_BASE_URL", "https://generativelanguage.googleapis.com")
    parsed = urlsplit(raw_base.strip())
    scheme = (parsed.scheme or "https").lower()
    host = (parsed.hostname or "").strip()
    if scheme not in ("http", "https") or not host:
        raise ContractError("GEMINI_NOT_CONFIGURED")
    port = parsed.port or (443 if scheme == "https" else 80)
    base_path = parsed.path.rstrip("/")
    if base_path.endswith("/v1beta/openai/chat/completions"):
        path = base_path
    elif base_path.endswith("/v1beta/openai"):
        path = base_path + "/chat/completions"
    elif base_path.endswith("/v1beta"):
        path = base_path + "/openai/chat/completions"
    else:
        path = base_path + "/v1beta/openai/chat/completions"

    model = (
        normalize_agent_model(requested_model)
        or normalize_agent_model(os.getenv("UD_GEMINI_MODEL"))
        or DEFAULT_GEMINI_AGENT_MODEL
    )
    return scheme, host, port, path, model, api_key


def _gemini_direct_is_configured() -> bool:
    try:
        _gemini_direct_profile()
        return True
    except (ContractError, ImportError, OSError, ValueError):
        return False


def _custom_openai_profile(
    requested_model: str | None = None,
) -> tuple[str, str, int, str, str, str | None, bool]:
    """Resolve `(scheme, host, port, path, model, api_key, is_loopback)` for `custom_openai`."""
    raw_base = _read_setting("UD_CUSTOM_OPENAI_BASE_URL", "")
    if not raw_base:
        raise ContractError("CUSTOM_OPENAI_NOT_CONFIGURED")
    parsed = urlsplit(raw_base.strip())
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").strip()
    if scheme not in ("http", "https") or not host:
        raise ContractError("CUSTOM_OPENAI_NOT_CONFIGURED")
    port = parsed.port or (443 if scheme == "https" else 80)
    base_path = parsed.path.rstrip("/")
    if base_path.endswith("/chat/completions"):
        path = base_path
    elif base_path.endswith("/v1") or base_path.endswith("/v1beta"):
        path = base_path + "/chat/completions"
    else:
        path = base_path + "/v1/chat/completions"

    model = (
        normalize_agent_model(requested_model)
        or normalize_agent_model(_read_setting("UD_CUSTOM_OPENAI_MODEL", ""))
    )
    if not model:
        raise ContractError("CUSTOM_OPENAI_NOT_CONFIGURED")

    api_key = _read_setting("UD_CUSTOM_OPENAI_API_KEY", "") or None
    is_loopback = host.lower() in _LOOPBACK_HOSTS
    return scheme, host, port, path, model, api_key, is_loopback


def _custom_openai_is_configured(*, loopback_only: bool = False) -> bool:
    try:
        _s, _h, _p, _path, _m, _k, is_loopback = _custom_openai_profile()
        return is_loopback if loopback_only else True
    except (ContractError, ImportError, OSError, ValueError):
        return False


def _relay_agent_profile(requested_model: str | None = None) -> tuple[str, str, str]:
    """Resolve UrbanDraw relay `(host, model, token)` with `gemini-helium` promoted as default."""
    host, default_model, token = _relay_profile()
    norm_req = normalize_agent_model(requested_model)
    if norm_req:
        if norm_req not in _RELAY_MODELS:
            raise ContractError("INVALID_MODEL")
        return host, norm_req, token
    env_relay = normalize_agent_model(os.getenv("UD_RELAY_MODEL"))
    if env_relay and env_relay in _RELAY_MODELS:
        return host, env_relay, token
    norm_default = normalize_agent_model(default_model)
    if norm_default in _RELAY_MODELS and norm_default != "deepseek-flash":
        return host, norm_default, token
    return host, DEFAULT_GEMINI_AGENT_MODEL, token


def resolve_agent_provider(
    provider_mode: str = "auto",
    *,
    model: str | None = None,
    folder: Path | str | None = None,
    project_id: str | None = None,
) -> tuple[str, dict[str, Any] | None, bool]:
    """Resolve L5-A agent provider (`gemini_direct` | `urbandraw_relay` | `deepseek` | `custom_openai`).

    Strictly rejects `ollama_local` (not exposed in L5-A routes/UI).
    Enforces `CourseTemplateStore`:
      - `manual_only` -> StoreError("COURSE_POLICY_VIOLATION", 403)
      - `local_only` -> permits strictly loopback `custom_openai` when configured, else 403.
    Returns `(provider, course_template, is_loopback)`.
    """
    mode = str(provider_mode or "auto").strip().lower()
    if mode not in AGENT_PROVIDER_MODES:
        raise ContractError("INVALID_PROVIDER_MODE")

    resolved_folder, resolved_pid = _resolve_ledger_target(project_id, folder)
    tpl, allowed_modes = _get_active_course_policy(resolved_folder, resolved_pid)

    allow_local = allowed_modes is None or ("local_only" in allowed_modes)
    allow_remote = allowed_modes is None or ("deepseek_redacted" in allowed_modes)

    if allowed_modes is not None and not allow_local and not allow_remote:
        raise StoreError("COURSE_POLICY_VIOLATION", 403)

    if mode == "custom_openai":
        _s, _h, _p, _path, _m, _k, is_loopback = _custom_openai_profile()
        if is_loopback:
            if not allow_local:
                raise StoreError("COURSE_POLICY_VIOLATION", 403)
            return "custom_openai", tpl, True
        if not allow_remote:
            raise StoreError("COURSE_POLICY_VIOLATION", 403)
        return "custom_openai", tpl, False

    if mode in ("gemini_direct", "urbandraw_relay", "deepseek"):
        if not allow_remote:
            raise StoreError("COURSE_POLICY_VIOLATION", 403)
        return mode, tpl, False

    # mode == "auto"
    if not allow_remote and allow_local:
        if _custom_openai_is_configured(loopback_only=True):
            return "custom_openai", tpl, True
        raise StoreError("COURSE_POLICY_VIOLATION", 403)

    if allow_remote:
        norm_req = (normalize_agent_model(model) or "").lower()
        if norm_req.startswith("deepseek-"):
            preferred_url = ""
            try:
                url, _mdl = _configured_profile()
                preferred_url = f"{url.scheme}://{url.netloc}".lower()
            except (ContractError, ValueError, OSError, ImportError):
                preferred_url = ""
            relay_preferred = any(h in preferred_url for h in _RELAY_HOSTS)
            if norm_req in _RELAY_MODELS and relay_preferred and _relay_is_configured():
                return "urbandraw_relay", tpl, False
            if _deepseek_is_configured():
                return "deepseek", tpl, False
            if norm_req in _RELAY_MODELS and _relay_is_configured():
                return "urbandraw_relay", tpl, False
        if _gemini_direct_is_configured():
            return "gemini_direct", tpl, False
        if _relay_is_configured():
            return "urbandraw_relay", tpl, False
        if _deepseek_is_configured():
            return "deepseek", tpl, False
        if _custom_openai_is_configured(loopback_only=False):
            _s, _h, _p, _path, _m, _k, is_loopback = _custom_openai_profile()
            return "custom_openai", tpl, is_loopback

    if allow_local and _custom_openai_is_configured(loopback_only=True):
        return "custom_openai", tpl, True

    raise ContractError("NO_LLM_PROVIDER_CONFIGURED")


def _sanitize_messages_for_provider(
    messages: list[dict[str, Any]],
    *,
    supports_vision: bool,
) -> tuple[list[dict[str, Any]], int]:
    """Prepare messages for upstream provider; strip `image_url` parts with clear note on text-only models."""
    out: list[dict[str, Any]] = []
    stripped_images = 0
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        cloned = dict(msg)
        content = cloned.get("content")
        if isinstance(content, list) and not supports_vision:
            text_chunks: list[str] = []
            for part in content:
                if not isinstance(part, dict):
                    continue
                ptype = str(part.get("type") or "").strip().lower()
                if ptype == "text" and isinstance(part.get("text"), str):
                    text_chunks.append(part["text"])
                elif ptype == "image_url":
                    stripped_images += 1
                    text_chunks.append("[图像附件已省略：当前文本模型不支持视觉输入]")
            cloned["content"] = "\n".join(ch for ch in text_chunks if ch) or ""
        out.append(cloned)
    return out, stripped_images


def _parse_openai_tool_calls(raw_tool_calls: Any) -> list[dict[str, Any]]:
    """Normalize OpenAI `message.tool_calls` -> `[{id, name, arguments_dict, raw_arguments}]`."""
    if not isinstance(raw_tool_calls, list):
        return []
    parsed_calls: list[dict[str, Any]] = []
    for item in raw_tool_calls:
        if not isinstance(item, dict):
            continue
        fn = item.get("function")
        if not isinstance(fn, dict):
            continue
        name = str(fn.get("name") or "").strip()
        if not name:
            continue
        call_id = str(item.get("id") or f"call_{uuid4().hex[:10]}").strip()
        raw_args = fn.get("arguments")
        args_dict: dict[str, Any] = {}
        parse_error: str | None = None
        if isinstance(raw_args, dict):
            args_dict = dict(raw_args)
            raw_args_str = json.dumps(args_dict, ensure_ascii=False, sort_keys=True)
        elif isinstance(raw_args, str):
            raw_args_str = raw_args
            stripped = raw_args.strip()
            if stripped:
                try:
                    loaded = json.loads(stripped)
                    if isinstance(loaded, dict):
                        args_dict = loaded
                    else:
                        parse_error = "TOOL_ARGUMENTS_NOT_OBJECT"
                except Exception as exc:
                    parse_error = f"INVALID_TOOL_ARGUMENTS_JSON: {exc}"
        elif raw_args is None:
            raw_args_str = "{}"
        else:
            raw_args_str = str(raw_args)
            parse_error = "TOOL_ARGUMENTS_NOT_OBJECT"

        entry: dict[str, Any] = {
            "id": call_id,
            "name": name,
            "arguments_dict": args_dict,
            "raw_arguments": raw_args_str,
        }
        if parse_error:
            entry["parse_error"] = parse_error
        parsed_calls.append(entry)
    return parsed_calls


def _extract_usage_dict(body: dict[str, Any]) -> dict[str, int | None] | None:
    """Extract normalized token counters from OpenAI / Gemini / DeepSeek response JSON.

    Preserves `thought_tokens` alongside `input_tokens`, `output_tokens`, `cache_read_tokens`,
    and `total_tokens`, and NEVER fabricates `0` when a counter is omitted by the provider.
    """
    from src.utils.provider_usage import parse_provider_usage

    usage = parse_provider_usage(body)
    if usage and not usage.invalid:
        return {
            "input_tokens": usage.input_tokens,
            "output_tokens": usage.output_tokens,
            "cache_read_tokens": usage.cache_read_tokens,
            "thought_tokens": usage.thought_tokens,
            "total_tokens": usage.total_tokens,
        }
    raw_u = body.get("usage")
    if not isinstance(raw_u, dict):
        return None

    def _int_or_none(v: Any) -> int | None:
        if isinstance(v, bool) or v is None:
            return None
        try:
            iv = int(v)
            return iv if iv >= 0 else None
        except (TypeError, ValueError):
            return None

    in_tok = _int_or_none(raw_u.get("prompt_tokens") if "prompt_tokens" in raw_u else raw_u.get("input_tokens"))
    out_tok = _int_or_none(
        raw_u.get("completion_tokens") if "completion_tokens" in raw_u else raw_u.get("output_tokens")
    )
    details = raw_u.get("prompt_tokens_details") if isinstance(raw_u.get("prompt_tokens_details"), dict) else {}
    comp_details = (
        raw_u.get("completion_tokens_details")
        if isinstance(raw_u.get("completion_tokens_details"), dict)
        else {}
    )
    cache_tok = _int_or_none(
        raw_u.get("prompt_cache_hit_tokens")
        if "prompt_cache_hit_tokens" in raw_u
        else details.get("cached_tokens", raw_u.get("cached_tokens"))
    )
    thought_tok = _int_or_none(
        comp_details.get("reasoning_tokens")
        if "reasoning_tokens" in comp_details
        else raw_u.get(
            "reasoning_tokens",
            raw_u.get("thought_tokens", raw_u.get("total_thought_tokens")),
        )
    )
    tot_tok = _int_or_none(raw_u.get("total_tokens"))
    if tot_tok is None and in_tok is not None and out_tok is not None:
        tot_tok = in_tok + out_tok
    if in_tok is None and out_tok is None and thought_tok is None and tot_tok is None:
        return None
    return {
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "cache_read_tokens": cache_tok,
        "thought_tokens": thought_tok,
        "total_tokens": tot_tok,
    }


def call_tool_chat_turn(
    *,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    provider_mode: str = "auto",
    model: str | None = None,
    thinking_level: str | None = None,
    project_id: str | None = None,
    folder: Path | str | None = None,
    opt_in: bool = False,
    public_data: bool = False,
    max_tokens: int = 2048,
    trace_id: str | None = None,
    timeout: int = 90,
) -> dict[str, Any]:
    """Execute one native OpenAI-compatible tool-calling (+ optional vision) turn for L5-A Agent.

    Supports `gemini_direct` (default `gemini-helium`), `urbandraw_relay`, `deepseek`, and `custom_openai`.
    Enforces `CourseTemplateStore` (`manual_only` -> 403 `COURSE_POLICY_VIOLATION`) and outbound consent flags,
    strips/notes images for text-only models, parses native `tool_calls`, and logs real tokens/cost into
    `UsageLedgerStore` (`skill_id="l5_agent_turn"`).
    """
    tid = str(trace_id or f"tr_{uuid4().hex[:12]}")
    cid = f"llm_{uuid4().hex[:12]}"
    resolved_folder, resolved_pid = _resolve_ledger_target(project_id, folder)
    started = perf_counter()

    def _record(
        *,
        provider: str,
        resolved_model: str | None,
        usage: dict[str, int | None] | None,
        status: str,
        error_code: str | None = None,
        explicit_charge_cny: float | None = None,
    ) -> float:
        latency_ms = max(0, int(round((perf_counter() - started) * 1000.0)))
        in_tok = usage.get("input_tokens") if isinstance(usage, dict) else None
        out_tok = usage.get("output_tokens") if isinstance(usage, dict) else None
        cache_tok = usage.get("cache_read_tokens") if isinstance(usage, dict) else None
        tot_tok = usage.get("total_tokens") if isinstance(usage, dict) else None
        cost_cny = estimate_llm_cost_cny(
            provider,
            resolved_model,
            in_tok,
            out_tok,
            cache_tok,
            explicit_charged_cny=explicit_charge_cny,
        )
        if resolved_folder is not None and resolved_pid:
            try:
                UsageLedgerStore(resolved_folder, resolved_pid).record_call(
                    call_id=cid,
                    trace_id=tid,
                    skill_id="l5_agent_turn",
                    provider=provider,
                    model=resolved_model,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    cache_read_tokens=cache_tok,
                    total_tokens=tot_tok,
                    estimated_cost_cny=cost_cny,
                    latency_ms=latency_ms,
                    status=status,
                    error_code=error_code,
                )
                return cost_cny
            except Exception:
                pass
        emit_structured_log(
            "llm_call",
            level=logging.INFO if status == "ok" else logging.WARNING,
            trace_id=tid,
            project_id=resolved_pid,
            skill_id="l5_agent_turn",
            call_id=cid,
            provider=provider,
            model=resolved_model,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cache_read_tokens=cache_tok,
            total_tokens=tot_tok,
            estimated_cost_cny=cost_cny,
            latency_ms=latency_ms,
            status=status,
            error_code=error_code,
        )
        return cost_cny

    # 1. Resolve provider & enforce course policy
    try:
        provider, _tpl, is_loopback = resolve_agent_provider(
            provider_mode,
            model=model,
            folder=resolved_folder,
            project_id=resolved_pid,
        )
    except StoreError as exc:
        _record(provider=str(provider_mode), resolved_model=model, usage=None, status="blocked", error_code=exc.code)
        raise
    except ContractError as exc:
        _record(provider=str(provider_mode), resolved_model=model, usage=None, status="error", error_code=exc.code)
        raise

    # 2. Enforce outbound consent for any non-loopback endpoint
    if not is_loopback and (opt_in is not True or public_data is not True):
        _record(provider=provider, resolved_model=model, usage=None, status="blocked", error_code="OUTBOUND_CONSENT_REQUIRED")
        raise ContractError("OUTBOUND_CONSENT_REQUIRED")

    # 3. Resolve provider connection parameters & model
    scheme = "https"
    host = ""
    port = 443
    path = "/v1/chat/completions"
    actual_model = ""
    headers: dict[str, str] = {
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    status_map: dict[int, str] = {}
    default_error = "PROVIDER_UNAVAILABLE"
    explicit_zero_cost = False

    try:
        if provider == "gemini_direct":
            scheme, host, port, path, actual_model, api_key = _gemini_direct_profile(model)
            headers["Authorization"] = "Bearer " + api_key
            status_map = {
                401: "GEMINI_AUTH_ERROR",
                403: "GEMINI_AUTH_ERROR",
                402: "GEMINI_QUOTA_EXCEEDED",
                429: "GEMINI_RATE_LIMITED",
            }
            default_error = "GEMINI_UNAVAILABLE"
        elif provider == "urbandraw_relay":
            host, actual_model, token = _relay_agent_profile(model)
            scheme, port, path = "https", 443, "/v1/chat/completions"
            headers["Authorization"] = "Bearer " + token
            headers["Idempotency-Key"] = "ag_" + uuid4().hex
            status_map = {
                401: "RELAY_LOGIN_REQUIRED",
                403: "RELAY_LOGIN_REQUIRED",
                402: "RELAY_BALANCE_LOW",
                429: "RELAY_RATE_LIMITED",
            }
            default_error = "RELAY_UNAVAILABLE"
        elif provider == "deepseek":
            host, ds_default_model, key = _deepseek_profile()
            scheme, port, path = "https", 443, _DEEPSEEK_PATH
            req_model = str(model or "").strip()
            actual_model = (
                ds_default_model
                if not req_model or req_model.lower().startswith("gemini-")
                else req_model
            )
            headers["Authorization"] = "Bearer " + key
            status_map = {
                401: "DEEPSEEK_AUTH_ERROR",
                403: "DEEPSEEK_AUTH_ERROR",
                402: "DEEPSEEK_BALANCE_LOW",
                429: "DEEPSEEK_RATE_LIMITED",
            }
            default_error = "DEEPSEEK_UNAVAILABLE"
        elif provider == "custom_openai":
            scheme, host, port, path, actual_model, api_key, is_loopback_now = _custom_openai_profile(model)
            if api_key:
                headers["Authorization"] = "Bearer " + api_key
            explicit_zero_cost = is_loopback_now
            status_map = {
                401: "CUSTOM_OPENAI_AUTH_ERROR",
                403: "CUSTOM_OPENAI_AUTH_ERROR",
                429: "CUSTOM_OPENAI_RATE_LIMITED",
            }
            default_error = "CUSTOM_OPENAI_UNAVAILABLE"
        else:
            raise ContractError("INVALID_PROVIDER_MODE")
    except ContractError as exc:
        _record(provider=provider, resolved_model=model, usage=None, status="error", error_code=exc.code)
        raise

    # 4. Sanitize messages for vision vs text-only models and build payload
    vision_ok = is_vision_capable_model(provider, actual_model)
    wire_messages, stripped_images = _sanitize_messages_for_provider(messages, supports_vision=vision_ok)

    payload: dict[str, Any] = {
        "model": actual_model,
        "stream": False,
        "temperature": 0.2,
        "max_tokens": max(64, int(max_tokens)),
        "messages": wire_messages,
    }
    reasoning_effort = normalize_text_model_thinking_effort(
        actual_model,
        thinking_level,
        provider_kind=provider,
    )
    if reasoning_effort is not None:
        payload["reasoning_effort"] = reasoning_effort
        if actual_model == "deepseek-flash":
            payload["thinking"] = {"type": "disabled" if reasoning_effort == "none" else "enabled"}
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"

    # 5. Execute HTTP request & parse response
    try:
        body, charged_cny = _http_post_json(
            scheme=scheme,
            host=host,
            port=port,
            path=path,
            payload=payload,
            headers=headers,
            timeout=max(10, int(timeout)),
            status_map=status_map,
            default_error=default_error,
        )
        choices = body.get("choices")
        if not isinstance(choices, list) or len(choices) < 1 or not isinstance(choices[0], dict) or body.get("error"):
            raise ContractError(f"{provider.upper()}_INVALID_REPLY")
        choice0 = choices[0]
        message = choice0.get("message")
        if not isinstance(message, dict):
            raise ContractError(f"{provider.upper()}_INVALID_REPLY")

        raw_content = message.get("content")
        content_text = raw_content if isinstance(raw_content, str) else ""
        raw_reasoning = message.get("reasoning_content")
        if not isinstance(raw_reasoning, str):
            raw_reasoning = message.get("reasoning")
        reasoning_text = raw_reasoning.strip() if isinstance(raw_reasoning, str) and raw_reasoning.strip() else None
        parsed_tool_calls = _parse_openai_tool_calls(message.get("tool_calls"))
        finish_reason = str(choice0.get("finish_reason") or ("tool_calls" if parsed_tool_calls else "stop"))

        usage_dict = _extract_usage_dict(body)
        resp_model = normalize_agent_model(str(body.get("model") or actual_model)) or actual_model
        explicit_charge = 0.0 if explicit_zero_cost else charged_cny

        cost_cny = _record(
            provider=provider,
            resolved_model=resp_model,
            usage=usage_dict,
            status="ok",
            explicit_charge_cny=explicit_charge,
        )
        latency_ms = max(0, int(round((perf_counter() - started) * 1000.0)))
        return {
            "call_id": cid,
            "trace_id": tid,
            "provider": provider,
            "model": resp_model,
            "content": content_text,
            "reasoning_content": reasoning_text,
            "reasoning_effort": reasoning_effort,
            "tool_calls": parsed_tool_calls,
            "finish_reason": finish_reason,
            "usage": usage_dict,
            "estimated_cost_cny": cost_cny,
            "actual_cost_yuan": explicit_charge,
            "latency_ms": latency_ms,
            "raw_message": message,
            "images_stripped": stripped_images,
        }
    except ContractError as exc:
        _record(provider=provider, resolved_model=actual_model, usage=None, status="error", error_code=exc.code)
        raise
