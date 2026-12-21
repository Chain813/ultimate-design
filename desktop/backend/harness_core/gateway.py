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

PROVIDER_MODES = ("auto", "deepseek", "urbandraw_relay", "ollama_local")
_LOCAL_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
_CHARGE_RE = re.compile(r"^\d{1,8}(?:\.\d{1,6})?$")
_DEFAULT_OLLAMA_MODEL = "qwen2.5:7b"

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
