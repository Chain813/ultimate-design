"""FastAPI Router for UrbanDraw Desktop Account Session, Wallet & Alipay Recharge Proxy.

Prefix: `/api/urban-draw` (mounted behind `verify_session_token` in `desktop/backend/main.py`).

Security invariants:
- The revocable least-privilege device token (`ud_dev_...`) is held strictly in memory
  (`_DEVICE_SESSION`) and NEVER written to `user_settings.json`, environment variables,
  logs, or HTTP responses.
- `get_active_urban_draw_device_token(target_base_url)` returns the device token ONLY
  when `is_urban_draw_relay(target_base_url)` is True, preventing credential leakage to
  Google or third-party proxy hosts.
- All outbound HTTP requests target `https://draw.jiyan.ink` with `follow_redirects=False`
  and a 10s timeout.
- Returned Alipay checkout URLs (`pay_url`) are strictly validated against
  `https://openapi.alipay.com/`.
- Order polling coalesces concurrent in-flight polls per `(account, session_epoch, order_no)`
  and strictly isolates orders across account disconnect / switch.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable, Iterator
from contextlib import contextmanager
import copy
import hashlib
import logging
import re
import threading
import time
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit
import uuid

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

if TYPE_CHECKING:
    import httpx

from src.config.user_settings import DEFAULT_SETTINGS, get_effective_setting
from src.engines.gemini_image_engine import (
    get_configured_gemini_api_key,
    is_urban_draw_relay,
    register_urban_draw_device_token_provider,
)
from src.engines.llm_engine import (
    get_fallback_text_models,
    normalize_text_model_thinking_effort,
    normalize_thinking_level_for_model,
    register_urban_draw_llm_token_provider,
)

logger = logging.getLogger("ultimateDESIGN.backend.urban_draw")

router = APIRouter(prefix="/api/urban-draw", tags=["urban-draw"])

TRUSTED_WEB_ORIGIN = "https://draw.jiyan.ink"
TRUSTED_API_ORIGIN = "https://draw.239020.xyz"
TRUSTED_ALIPAY_HOST = "openapi.alipay.com"
DEFAULT_MERCHANT_NAME = "官方认证收款商户"
UPSTREAM_TIMEOUT_SEC = 10.0

_ORDER_NO_RE = re.compile(r"^[A-Za-z0-9_-]{4,128}$")
_ACCOUNT_KEY_RE = re.compile(r"^u_[0-9a-f]{16}$")
_SECRET_FIELD_NAMES = frozenset({"device_token", "access_token", "api_key", "token", "secret"})
_MAX_TRACKED_ORDERS = 500


def _empty_chat_sync_capabilities() -> dict[str, Any]:
    return {
        "auth_mode": "",
        "owner": "",
        "epoch": -1,
        "enabled": False,
        "authorized": False,
        "readonly": False,
        "account_key": "",
    }


_DEFAULT_WALLET_CHAT_FIELDS: dict[str, Any] = {
    "chat_cloud_enabled": False,
    "chat_storage_readonly": False,
    "chat_sync_authorized": False,
    "account_key": "",
}

_SESSION_LOCK = threading.RLock()
_DEVICE_SESSION: dict[str, Any] | None = None
_SESSION_EPOCH: int = 0
_ORDER_OWNERS: OrderedDict[str, tuple[str, int]] = OrderedDict()
_CHAT_SYNC_CAPABILITIES: dict[str, Any] = _empty_chat_sync_capabilities()
_SESSION_RESET_LISTENERS: list[Callable[[], None]] = []

_POLL_LOCK = threading.Lock()
_TEXT_MODELS_CACHE_LOCK = threading.Lock()
_TEXT_MODELS_CACHE_TTL_SEC = 120.0
_TEXT_MODELS_CACHE: tuple[float, list[dict[str, Any]]] | None = None

_VALID_THINKING_CONTROLS = frozenset({"level", "budget", "effort"})
_VALID_TEXT_PROVIDERS = frozenset({"gemini", "deepseek"})


def clear_text_models_cache() -> None:
    """Reset the in-memory live text-model catalog TTL cache."""
    global _TEXT_MODELS_CACHE
    with _TEXT_MODELS_CACHE_LOCK:
        _TEXT_MODELS_CACHE = None


def _normalize_live_thinking_levels(raw_levels: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_levels, list):
        return []
    out: list[dict[str, Any]] = []
    seen_values: set[str] = set()
    for item in raw_levels:
        if not isinstance(item, dict):
            continue
        value = str(item.get("value") or "").strip().lower()
        if not value or value in seen_values:
            continue
        label = str(item.get("label") or value).strip()
        desc = str(item.get("desc") or "").strip()
        wire_key = str(item.get("wire_key") or "").strip()
        wire_value = item.get("wire_value")
        if wire_key not in ("thinkingLevel", "thinkingBudget", "reasoning_effort"):
            continue
        if not isinstance(wire_value, (str, int)) or isinstance(wire_value, bool):
            continue
        seen_values.add(value)
        out.append(
            {
                "value": value,
                "label": label,
                "desc": desc,
                "wire_key": wire_key,
                "wire_value": wire_value,
                "include_thoughts": bool(item.get("include_thoughts", True)),
                "is_default": bool(item.get("is_default", False)),
            }
        )
    return out


def _normalize_live_text_model_entry(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    model_id = str(raw.get("id") or "").strip()
    provider = str(raw.get("provider") or "").strip().lower()
    thinking_control = str(raw.get("thinking_control") or "").strip().lower()
    default_thinking = str(raw.get("default_thinking_level") or "").strip().lower()
    if (
        not model_id
        or provider not in _VALID_TEXT_PROVIDERS
        or thinking_control not in _VALID_THINKING_CONTROLS
        or not default_thinking
    ):
        return None
    levels = _normalize_live_thinking_levels(raw.get("thinking_levels"))
    if not levels or not any(lvl["value"] == default_thinking for lvl in levels):
        return None

    short_label = str(raw.get("short_label") or raw.get("shortLabel") or model_id).strip()
    label = str(raw.get("label") or short_label).strip()
    entry: dict[str, Any] = {
        "id": model_id,
        "short_label": short_label,
        "shortLabel": short_label,
        "label": label,
        "provider": provider,
        "recommended": bool(raw.get("recommended", False)),
        "thinking_control": thinking_control,
        "default_thinking_level": default_thinking,
        "thinking_levels": levels,
    }
    for opt_key in (
        "tier",
        "release_tag",
        "context_window",
        "note",
        "billing_note",
        "supports_vision",
        "supports_tools",
        "billed_rmb_per_1m",
        "estimated_turn_yuan",
    ):
        if opt_key in raw and raw[opt_key] is not None:
            entry[opt_key] = _strip_secret_fields(raw[opt_key])
    return entry


class _InFlightPoll:
    def __init__(self) -> None:
        self.event = threading.Event()
        self.status_code: int = 0
        self.payload: dict[str, Any] = {}
        self.headers: dict[str, str] = {}
        self.error_detail: str = ""
        self.error_status: int = 0


_IN_FLIGHT_POLLS: dict[tuple[str, int, str], _InFlightPoll] = {}


def _sanitize_trusted_api_origin(raw_url: str | None) -> str:
    cleaned = str(raw_url or "").strip()
    if not cleaned:
        return TRUSTED_API_ORIGIN
    try:
        parsed = urlsplit(cleaned)
        host = (parsed.hostname or "").rstrip(".").lower()
        if (
            parsed.scheme.lower() == "https"
            and host in ("draw.239020.xyz", "draw.jiyan.ink")
            and not parsed.username
            and not parsed.password
            and parsed.port in (None, 443)
        ):
            return f"https://{host}"
    except ValueError:
        pass
    return TRUSTED_API_ORIGIN


def _sanitize_trusted_web_origin(raw_url: str | None) -> str:
    cleaned = str(raw_url or "").strip()
    if not cleaned:
        return TRUSTED_WEB_ORIGIN
    try:
        parsed = urlsplit(cleaned)
        host = (parsed.hostname or "").rstrip(".").lower()
        if (
            parsed.scheme.lower() == "https"
            and host == "draw.jiyan.ink"
            and not parsed.username
            and not parsed.password
            and parsed.port in (None, 443)
        ):
            return TRUSTED_WEB_ORIGIN
    except ValueError:
        pass
    return TRUSTED_WEB_ORIGIN


def is_trusted_alipay_checkout_url(raw_url: str | None) -> bool:
    """Return True strictly for `https://openapi.alipay.com/...` without userinfo or non-443 port."""
    if not isinstance(raw_url, str):
        return False
    cleaned = raw_url.strip()
    if not cleaned.startswith("https://openapi.alipay.com/"):
        return False
    try:
        parsed = urlsplit(cleaned)
    except ValueError:
        return False
    if parsed.scheme.lower() != "https":
        return False
    if (parsed.hostname or "").rstrip(".").lower() != TRUSTED_ALIPAY_HOST:
        return False
    if parsed.username or parsed.password:
        return False
    if parsed.port not in (None, 443):
        return False
    return True


def _strip_secret_fields(obj: Any) -> Any:
    """Recursively strip any secret key fields or raw UrbanDraw token values from proxied payloads."""
    if isinstance(obj, dict):
        cleaned: dict[str, Any] = {}
        for k, v in obj.items():
            if str(k).lower() in _SECRET_FIELD_NAMES:
                continue
            if isinstance(v, str) and v.strip().startswith(("ud_live_", "ud_dev_")):
                continue
            cleaned[k] = _strip_secret_fields(v)
        return cleaned
    if isinstance(obj, list):
        return [_strip_secret_fields(item) for item in obj]
    return obj


def _mask_session_metadata(session: dict[str, Any] | None) -> dict[str, Any]:
    if not session or not session.get("device_token"):
        return {
            "connected": False,
            "device_id": "",
            "device_name": "",
            "email_masked": "",
            "username": "",
            "expires_at": "",
            "api_base_url": TRUSTED_API_ORIGIN,
            "web_base_url": TRUSTED_WEB_ORIGIN,
        }
    return {
        "connected": True,
        "device_id": str(session.get("device_id") or ""),
        "device_name": str(session.get("device_name") or ""),
        "email_masked": str(session.get("email_masked") or ""),
        "username": str(session.get("username") or ""),
        "expires_at": str(session.get("expires_at") or ""),
        "api_base_url": _sanitize_trusted_api_origin(session.get("api_base_url")),
        "web_base_url": _sanitize_trusted_web_origin(session.get("web_base_url")),
    }


def _token_fingerprint(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()[:16]


def _resolve_active_auth() -> tuple[str, str, str, int, dict[str, Any]]:
    """Return `(token, auth_mode, account_key, session_epoch, session_meta)` for UrbanDraw web API."""
    with _SESSION_LOCK:
        epoch = _SESSION_EPOCH
        if _DEVICE_SESSION and _DEVICE_SESSION.get("device_token"):
            tok = str(_DEVICE_SESSION["device_token"]).strip()
            did = str(_DEVICE_SESSION.get("device_id") or "")
            acct_key = f"dev:{did}:{_token_fingerprint(tok)}"
            return tok, "device", acct_key, epoch, _mask_session_metadata(_DEVICE_SESSION)

    base_url = str(
        get_effective_setting("GEMINI_API_BASE_URL", DEFAULT_SETTINGS["GEMINI_API_BASE_URL"])
        or DEFAULT_SETTINGS["GEMINI_API_BASE_URL"]
    ).strip()
    manual_key = get_configured_gemini_api_key()
    if manual_key and manual_key.startswith(("ud_live_", "ud_dev_")) and is_urban_draw_relay(base_url, manual_key):
        acct_key = f"key:{_token_fingerprint(manual_key)}"
        return manual_key, "manual_key", acct_key, epoch, _mask_session_metadata(None)

    return "", "", "", epoch, _mask_session_metadata(None)


def _record_order_owner(order_no: str, account_key: str, session_epoch: int) -> None:
    if not order_no:
        return
    with _SESSION_LOCK:
        _ORDER_OWNERS[order_no] = (account_key, session_epoch)
        _ORDER_OWNERS.move_to_end(order_no)
        while len(_ORDER_OWNERS) > _MAX_TRACKED_ORDERS:
            _ORDER_OWNERS.popitem(last=False)


def get_active_urban_draw_device_token(target_base_url: str) -> str:
    """Return the active in-memory device token ONLY when `target_base_url` is an UrbanDraw relay host."""
    if not is_urban_draw_relay(target_base_url):
        return ""
    with _SESSION_LOCK:
        if not _DEVICE_SESSION:
            return ""
        return str(_DEVICE_SESSION.get("device_token") or "").strip()


def register_session_reset_listener(fn: Callable[[], None]) -> None:
    """Register a callback invoked when the device session is cleared or replaced."""
    if not callable(fn):
        return
    with _SESSION_LOCK:
        if fn not in _SESSION_RESET_LISTENERS:
            _SESSION_RESET_LISTENERS.append(fn)


def _notify_session_reset_listeners() -> None:
    with _SESSION_LOCK:
        listeners = list(_SESSION_RESET_LISTENERS)
    for fn in listeners:
        try:
            fn()
        except Exception as exc:
            logger.warning("UrbanDraw session reset listener failed: %s", exc)


def clear_urban_draw_session(*, reset_orders: bool = False) -> None:
    """Clear the in-memory device session, reset verified chat capabilities, and bump session epoch."""
    global _DEVICE_SESSION, _SESSION_EPOCH, _CHAT_SYNC_CAPABILITIES
    with _SESSION_LOCK:
        _DEVICE_SESSION = None
        _SESSION_EPOCH += 1
        _CHAT_SYNC_CAPABILITIES = _empty_chat_sync_capabilities()
        if reset_orders:
            _ORDER_OWNERS.clear()
    _notify_session_reset_listeners()


def get_chat_sync_auth_context() -> dict[str, Any]:
    """Return latest verified cloud chat sync auth context for the active official ud_dev_ session."""
    with _SESSION_LOCK:
        epoch = _SESSION_EPOCH
        if not _DEVICE_SESSION or not _DEVICE_SESSION.get("device_token"):
            return {
                "enabled": False,
                "authorized": False,
                "readonly": False,
                "account_key": "",
                "device_id": "",
                "token": "",
                "epoch": epoch,
            }
        tok = str(_DEVICE_SESSION.get("device_token") or "").strip()
        did = str(_DEVICE_SESSION.get("device_id") or "")
        web_origin = _DEVICE_SESSION.get("web_base_url", TRUSTED_WEB_ORIGIN)
        api_origin = _DEVICE_SESSION.get("api_base_url", TRUSTED_API_ORIGIN)
        if not tok.startswith("ud_dev_") or not _official_origin(web_origin) or not _official_origin(api_origin):
            return {
                "enabled": False,
                "authorized": False,
                "readonly": False,
                "account_key": "",
                "device_id": did,
                "token": "",
                "epoch": epoch,
            }
        owner = f"dev:{did}:{_token_fingerprint(tok)}"
        caps = _CHAT_SYNC_CAPABILITIES
        if (caps.get("auth_mode"), caps.get("owner"), caps.get("epoch")) != ("device", owner, epoch):
            return {
                "enabled": False,
                "authorized": False,
                "readonly": False,
                "account_key": "",
                "device_id": did,
                "token": "",
                "epoch": epoch,
            }
        enabled = bool(caps.get("enabled"))
        authorized = bool(caps.get("authorized"))
        readonly = bool(caps.get("readonly"))
        account_key = str(caps.get("account_key") or "")
        return {
            "enabled": enabled,
            "authorized": authorized,
            "readonly": readonly,
            "account_key": account_key,
            "device_id": did,
            "token": tok if (authorized and enabled) else "",
            "epoch": epoch,
        }


# Register our host-scoped device token provider with Gemini image/video AND UrbanDraw text engines
register_urban_draw_device_token_provider(get_active_urban_draw_device_token)
register_urban_draw_llm_token_provider(get_active_urban_draw_device_token)


def _validate_chat_api_path(path: str) -> str:
    if not isinstance(path, str):
        raise ValueError("Invalid chat API path")
    clean = path.strip()
    if not clean or any(ch in clean for ch in ("\r", "\n", "\x00", "\\", "#")):
        raise ValueError("Invalid chat API path")
    path_only = clean.split("?", 1)[0]
    if path_only != "/api/chats" and not path_only.startswith("/api/chats/"):
        raise ValueError("Chat API path must target /api/chats")
    if "//" in path_only or "@" in path_only or ".." in path_only.split("/"):
        raise ValueError("Unsafe chat API path")
    return clean


def _upstream_request(
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    json_body: dict[str, Any] | None = None,
    timeout: float = UPSTREAM_TIMEOUT_SEC,
    origin: str = TRUSTED_WEB_ORIGIN,
    params: dict[str, Any] | None = None,
    files: Any = None,
    data: Any = None,
    content: bytes | None = None,
) -> httpx.Response:
    """Send a strict no-redirect request to the trusted UrbanDraw web origin."""
    import httpx

    if not _official_origin(origin):
        raise ValueError("Untrusted UrbanDraw origin")

    clean_path = path if path.startswith("/") else f"/{path}"
    url = f"{origin}{clean_path}"
    req_headers = {"Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    kwargs: dict[str, Any] = {
        "headers": req_headers,
        "follow_redirects": False,
        "timeout": timeout,
    }
    if params is not None:
        kwargs["params"] = params
    if files is not None or data is not None or content is not None:
        if files is not None:
            kwargs["files"] = files
        if data is not None:
            kwargs["data"] = data
        if content is not None:
            kwargs["content"] = content
    else:
        kwargs["json"] = json_body
    return httpx.request(method, url, **kwargs)


def upstream_chat_request(
    method: str,
    path: str,
    *,
    token: str,
    origin: str = TRUSTED_WEB_ORIGIN,
    headers: dict[str, str] | None = None,
    json_body: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
    files: Any = None,
    data: Any = None,
    content: bytes | None = None,
    timeout: float = UPSTREAM_TIMEOUT_SEC,
) -> httpx.Response:
    """Send an authenticated, official-origin, no-redirect request to `/api/chats/*` using `ud_dev_` only."""
    clean_tok = str(token or "").strip()
    if not clean_tok.startswith("ud_dev_"):
        raise ValueError("Cloud chat sync requires an active ud_dev_ device token")
    if not _official_origin(origin):
        raise ValueError("Cloud chat sync requires an official UrbanDraw origin")
    clean_path = _validate_chat_api_path(path)
    req_headers = {"Authorization": f"Bearer {clean_tok}"}
    if headers:
        req_headers.update(headers)
    return _upstream_request(
        method,
        clean_path,
        headers=req_headers,
        json_body=json_body,
        timeout=timeout,
        origin=origin,
        params=params,
        files=files,
        data=data,
        content=content,
    )


@contextmanager
def upstream_chat_stream(
    method: str,
    path: str,
    *,
    token: str,
    origin: str = TRUSTED_WEB_ORIGIN,
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
    timeout: float = UPSTREAM_TIMEOUT_SEC,
) -> Iterator[httpx.Response]:
    """Stream an authenticated, official-origin, no-redirect `/api/chats/*` response using `ud_dev_` only."""
    import httpx

    clean_tok = str(token or "").strip()
    if not clean_tok.startswith("ud_dev_"):
        raise ValueError("Cloud chat sync requires an active ud_dev_ device token")
    if not _official_origin(origin):
        raise ValueError("Cloud chat sync requires an official UrbanDraw origin")
    clean_path = _validate_chat_api_path(path)
    url = f"{origin}{clean_path}"
    req_headers = {"Accept": "application/json", "Authorization": f"Bearer {clean_tok}"}
    if headers:
        req_headers.update(headers)
    kwargs: dict[str, Any] = {
        "headers": req_headers,
        "follow_redirects": False,
        "timeout": timeout,
    }
    if params is not None:
        kwargs["params"] = params
    with httpx.stream(method, url, **kwargs) as resp:
        yield resp


def _parse_json_dict(resp: httpx.Response) -> dict[str, Any]:
    try:
        parsed = resp.json()
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass
    return {}


def _extract_error_message(resp: httpx.Response, fallback: str) -> str:
    body = _parse_json_dict(resp)
    err = body.get("error")
    if isinstance(err, dict) and err.get("message"):
        return str(err["message"])
    if isinstance(err, str) and err.strip():
        return err.strip()
    for key in ("detail", "message"):
        if body.get(key):
            return str(body[key])
    return fallback


def _is_relay_active_in_settings() -> bool:
    base_url = str(
        get_effective_setting("GEMINI_API_BASE_URL", DEFAULT_SETTINGS["GEMINI_API_BASE_URL"])
        or DEFAULT_SETTINGS["GEMINI_API_BASE_URL"]
    ).strip()
    llm_url = str(
        get_effective_setting("LLM_API_URL", DEFAULT_SETTINGS["LLM_API_URL"])
        or DEFAULT_SETTINGS["LLM_API_URL"]
    ).strip()
    manual_key = get_configured_gemini_api_key()
    return is_urban_draw_relay(base_url, manual_key) or is_urban_draw_relay(llm_url)


# ═══════════════════════════════════════════════════════════════════
# Request Schemas
# ═══════════════════════════════════════════════════════════════════


class UrbanDrawSessionPayload(BaseModel):
    device_token: str = Field(..., min_length=4, max_length=512)
    device_id: str = Field(default="", max_length=128)
    device_name: str = Field(default="", max_length=128)
    email_masked: str = Field(default="", max_length=256)
    username: str = Field(default="", max_length=128)
    expires_at: str = Field(default="", max_length=128)
    api_base_url: str = Field(default=TRUSTED_API_ORIGIN, max_length=256)
    web_base_url: str = Field(default=TRUSTED_WEB_ORIGIN, max_length=256)


class CreateUrbanDrawOrderRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    product_id: str | None = Field(default=None, max_length=128)
    amount_yuan: float | str | None = Field(default=None)
    custom_amount_yuan: float | str | None = Field(default=None)
    channel: str | None = Field(default=None, max_length=64)
    idempotency_key: str | None = Field(default=None, max_length=128)


# ═══════════════════════════════════════════════════════════════════
# Session Endpoints
# ═══════════════════════════════════════════════════════════════════


@router.post("/session")
def post_urban_draw_session(payload: UrbanDrawSessionPayload) -> dict[str, Any]:
    """Store the Electron-decrypted device session strictly in memory (never written to disk)."""
    global _DEVICE_SESSION, _SESSION_EPOCH, _CHAT_SYNC_CAPABILITIES

    clean_token = payload.device_token.strip()
    if not clean_token:
        raise HTTPException(status_code=400, detail="设备令牌不能为空")

    record = {
        "device_token": clean_token,
        "device_id": payload.device_id.strip(),
        "device_name": payload.device_name.strip(),
        "email_masked": payload.email_masked.strip(),
        "username": payload.username.strip(),
        "expires_at": payload.expires_at.strip(),
        "api_base_url": _sanitize_trusted_api_origin(payload.api_base_url),
        "web_base_url": _sanitize_trusted_web_origin(payload.web_base_url),
    }

    with _SESSION_LOCK:
        had_existing = bool(_DEVICE_SESSION and _DEVICE_SESSION.get("device_token"))
        _DEVICE_SESSION = record
        _SESSION_EPOCH += 1
        _CHAT_SYNC_CAPABILITIES = _empty_chat_sync_capabilities()
        meta = _mask_session_metadata(_DEVICE_SESSION)

    if had_existing:
        _notify_session_reset_listeners()

    return meta


@router.get("/session")
def get_urban_draw_session() -> dict[str, Any]:
    """Return safe masked metadata for the currently synced UrbanDraw device session."""
    with _SESSION_LOCK:
        return _mask_session_metadata(_DEVICE_SESSION)


@router.delete("/session")
def delete_urban_draw_session() -> dict[str, Any]:
    """Clear the active in-memory UrbanDraw device session."""
    clear_urban_draw_session()
    return {"status": "ok", "connected": False}


# ═══════════════════════════════════════════════════════════════════
# Wallet & Payment Proxy Endpoints
# ═══════════════════════════════════════════════════════════════════


# Canonical UrbanDraw wallet contract: one yuan = 10,000 native units, not 10**6.
# Never use this scale for an arbitrary Gemini gateway, or reconstruct a price from a wallet delta.
_UD_SCALE = 10_000
_ACTIVITY_LIMIT = 20


def _wallet_source_ok(mode: str) -> bool:
    if mode == "device":
        # Web operations always use the fixed no-redirect origin in _upstream_request.
        return True
    base = str(get_effective_setting("GEMINI_API_BASE_URL", "") or "").strip()
    return mode == "manual_key" and _official_origin(base)


def _official_origin(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        url = urlsplit(value)
        return (url.scheme == "https" and url.hostname in ("draw.239020.xyz", "draw.jiyan.ink")
                and url.port in (None, 443) and url.username is None and url.password is None
                and not url.query and not url.fragment)
    except ValueError:
        return False


def _known_wallet_contract(data: dict[str, Any]) -> bool:
    return (data.get("micro_per_yuan", _UD_SCALE) == _UD_SCALE
            and data.get("credit_unit", "CNY") in ("CNY", "人民币余额（元）")
            and data.get("site_name", "极研") in ("UrbanDraw", "极研")
            and all(key not in data or _official_origin(data[key]) for key in ("web_base_url", "api_base_url")))


def _native_int(value: Any) -> int | None:
    if isinstance(value, str) and re.fullmatch(r"-?[0-9]{1,16}", value):
        value = int(value)
    return value if type(value) is int and abs(value) <= 2**53 - 1 else None


def _wallet_amount(data: dict[str, Any]) -> tuple[int | None, str | None]:
    micro = _native_int(data.get("balance_micro"))
    for key in ("balance_yuan_exact", "balance_yuan"):
        amount = str(data.get(key, "")).strip()
        if re.fullmatch(r"-?[0-9]{1,16}(?:\.[0-9]{1,4})?", amount):
            return micro, amount
    if micro is None or not _known_wallet_contract(data):
        return None, None
    yuan, rest = divmod(abs(micro), _UD_SCALE)
    return micro, f"{'-' if micro < 0 else ''}{yuan}.{rest:04d}"


def _activity_rows(raw: list) -> tuple[list[dict[str, Any]], bool]:
    """Project only native amounts and a ledger ID/time. No account, key, reason or billing metadata."""
    from datetime import datetime

    rows, seen = [], set()
    for item in raw[:_ACTIVITY_LIMIT]:
        if not isinstance(item, dict):
            continue
        row_id = _native_int(item.get("id"))
        delta = _native_int(item.get("delta_micro"))
        after = _native_int(item.get("balance_after_micro"))
        if not row_id or row_id < 0 or row_id in seen or delta is None:
            continue
        if after is None and item.get("balance_after_micro") is not None:
            continue
        stamp = item.get("created_at")
        if not isinstance(stamp, str) or len(stamp) != 20:
            continue
        try:
            datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ")
        except ValueError:
            continue
        kind = item.get("kind")
        if kind not in ("prehold", "refund", "adjustment", "movement"):
            continue
        status = item.get("settlement") if kind == "prehold" and delta < 0 else None
        amount = _native_int(item.get("settled_micro"))
        shortfall = _native_int(item.get("shortfall_micro"))
        if status in ("preheld", "reserved", "dispatched", "reconcile_needed", "pending_reconcile"):
            amount = None
            shortfall = None
        elif status in ("shortfall_open", "partially_settled") and amount is not None and amount >= 0:
            shortfall = shortfall if shortfall is not None and shortfall > 0 else None
        elif status in ("refunded", "zero_cost_released") and amount == 0:
            shortfall = None
        elif status == "settled" and amount is not None and amount >= 0:
            shortfall = None
        else:
            amount = status = shortfall = None
        seen.add(row_id)
        row_obj = {"id": row_id, "created_at": stamp, "kind": kind, "delta_micro": delta,
                   "balance_after_micro": after, "settlement": status, "settled_micro": amount}
        if shortfall is not None:
            row_obj["shortfall_micro"] = shortfall
        rows.append(row_obj)
    return rows, len(raw) != len(rows)


@router.get("/wallet/activity")
def get_urban_draw_activity(request: Request) -> JSONResponse:
    """Read only one page of the current account's wallet; no fallback to privileged /me."""
    import httpx

    def result(status: str, **fields: Any) -> JSONResponse:
        return JSONResponse({"status": status, **fields}, headers={"Cache-Control": "no-store"})

    params = request.query_params
    before = _native_int(params.get("before"))
    if params and (len(params.multi_items()) != 1 or before is None or before <= 0):
        raise HTTPException(400, "流水分页参数无效")
    token, mode, owner, epoch, _ = _resolve_active_auth()
    if not token:
        return result("disconnected")
    if (not _wallet_source_ok(mode) or not owner or
            not token.startswith("ud_dev_" if mode == "device" else "ud_live_")):
        return result("unavailable")
    path = "/api/wallet/transactions" + (f"?before={before}" if before else "")
    try:
        resp = _upstream_request("GET", path, headers={"Authorization": f"Bearer {token}"})
    except httpx.HTTPError:
        return result("unavailable")
    if _resolve_active_auth()[1:4] != (mode, owner, epoch) or not _wallet_source_ok(mode):
        return result("changed")
    if resp.status_code in (401, 403, 404, 429):
        return result({401: "restricted", 403: "restricted", 404: "unsupported", 429: "limited"}[resp.status_code])
    if resp.status_code != 200:
        return result("unavailable")
    payload = _parse_json_dict(resp)
    logs = payload.get("rows")
    if (payload.get("status") != "ok" or payload.get("micro_per_yuan") != _UD_SCALE
            or payload.get("limit") != _ACTIVITY_LIMIT or not isinstance(logs, list)
            or not _known_wallet_contract(payload) or "next_before" not in payload):
        return result("unavailable")
    rows, partial = _activity_rows(logs)
    ids = [r["id"] for r in rows]
    if ids != sorted(ids, reverse=True) or (before and ids and ids[0] >= before):
        return result("unavailable")
    cursor = _native_int(payload["next_before"])
    if payload["next_before"] is not None and (
            len(rows) != _ACTIVITY_LIMIT or cursor != rows[-1]["id"] or partial):
        return result("unavailable")
    return result("ok", rows=rows, partial=partial, limit=_ACTIVITY_LIMIT, micro_per_yuan=_UD_SCALE, next_before=cursor)


@router.get("/wallet")
def get_urban_draw_wallet() -> dict[str, Any]:
    """Fetch UrbanDraw wallet summary using active device session or relay `ud_live_` key."""
    global _CHAT_SYNC_CAPABILITIES

    token, auth_mode, owner, epoch, session_meta = _resolve_active_auth()
    relay_active = _is_relay_active_in_settings()

    if not token or not _wallet_source_ok(auth_mode):
        return {
            "connected": False,
            "available": False,
            "relay_active": relay_active,
            "auth_mode": "",
            "email_masked": "",
            "username": "",
            "balance_micro": None,
            "balance_yuan": None,
            "alipay_ready": False,
            "site_name": "极研",
            "credit_unit": "CNY",
            "merchant_name": DEFAULT_MERCHANT_NAME,
            **_DEFAULT_WALLET_CHAT_FIELDS,
        }

    import httpx

    try:
        resp = _upstream_request(
            "GET",
            "/api/wallet/summary",
            headers={"Authorization": f"Bearer {token}"},
            timeout=UPSTREAM_TIMEOUT_SEC,
        )
    except httpx.HTTPError:
        return {
            "connected": True,
            "available": False,
            "relay_active": relay_active,
            "auth_mode": auth_mode,
            "email_masked": session_meta.get("email_masked", ""),
            "username": session_meta.get("username", ""),
            "balance_micro": None,
            "balance_yuan": None,
            "alipay_ready": False,
            "site_name": "极研",
            "credit_unit": "CNY",
            "merchant_name": DEFAULT_MERCHANT_NAME,
            **_DEFAULT_WALLET_CHAT_FIELDS,
        }

    if _resolve_active_auth()[1:4] != (auth_mode, owner, epoch) or not _wallet_source_ok(auth_mode):
        return {
            "connected": False,
            "available": False,
            "auth_mode": "",
            "email_masked": "",
            "username": "",
            "balance_micro": None,
            "balance_yuan": None,
            "alipay_ready": False,
            "site_name": "极研",
            "credit_unit": "CNY",
            "merchant_name": DEFAULT_MERCHANT_NAME,
            **_DEFAULT_WALLET_CHAT_FIELDS,
        }

    if resp.status_code in (401, 403):
        should_reset = False
        if auth_mode == "device":
            with _SESSION_LOCK:
                if _SESSION_EPOCH == epoch:
                    _CHAT_SYNC_CAPABILITIES = _empty_chat_sync_capabilities()
                    should_reset = True
        if should_reset:
            _notify_session_reset_listeners()
        return {
            "connected": False,
            "available": False,
            "auth_expired": True,
            "relay_active": relay_active,
            "auth_mode": auth_mode,
            "email_masked": session_meta.get("email_masked", ""),
            "username": session_meta.get("username", ""),
            "balance_micro": None,
            "balance_yuan": None,
            "alipay_ready": False,
            "site_name": "极研",
            "credit_unit": "CNY",
            "merchant_name": DEFAULT_MERCHANT_NAME,
            **_DEFAULT_WALLET_CHAT_FIELDS,
        }

    if resp.status_code != 200:
        return {
            "connected": True,
            "available": False,
            "relay_active": relay_active,
            "auth_mode": auth_mode,
            "email_masked": session_meta.get("email_masked", ""),
            "username": session_meta.get("username", ""),
            "balance_micro": None,
            "balance_yuan": None,
            "alipay_ready": False,
            "site_name": "极研",
            "credit_unit": "CNY",
            "merchant_name": DEFAULT_MERCHANT_NAME,
            **_DEFAULT_WALLET_CHAT_FIELDS,
        }

    raw_data = _strip_secret_fields(_parse_json_dict(resp))
    if not raw_data or raw_data.get("status", "ok") != "ok":
        return {
            "connected": True,
            "available": False,
            "relay_active": relay_active,
            "auth_mode": auth_mode,
            "email_masked": session_meta.get("email_masked", ""),
            "username": session_meta.get("username", ""),
            "balance_micro": None,
            "balance_yuan": None,
            "alipay_ready": False,
            "site_name": "极研",
            "credit_unit": "CNY",
            "merchant_name": DEFAULT_MERCHANT_NAME,
            **_DEFAULT_WALLET_CHAT_FIELDS,
        }

    balance_micro, balance_yuan = _wallet_amount(raw_data)

    if balance_micro is None and balance_yuan is None:
        return {
            "connected": True,
            "available": False,
            "relay_active": relay_active,
            "auth_mode": auth_mode,
            "email_masked": str(raw_data.get("email_masked") or session_meta.get("email_masked") or ""),
            "username": str(raw_data.get("username") or session_meta.get("username") or ""),
            "balance_micro": None,
            "balance_yuan": None,
            "alipay_ready": bool(raw_data.get("alipay_ready", False)),
            "site_name": str(raw_data.get("site_name") or "极研"),
            "credit_unit": str(raw_data.get("credit_unit") or "CNY"),
            "merchant_name": str(raw_data.get("merchant_name") or DEFAULT_MERCHANT_NAME),
            **_DEFAULT_WALLET_CHAT_FIELDS,
        }

    chat_cloud_enabled = False
    chat_storage_readonly = False
    chat_sync_authorized = False
    account_key = ""
    if auth_mode == "device" and token.startswith("ud_dev_") and _known_wallet_contract(raw_data):
        chat_cloud_enabled = raw_data.get("chat_cloud_enabled") is True
        chat_storage_readonly = raw_data.get("chat_storage_readonly") is True
        chat_sync_authorized = raw_data.get("chat_sync_authorized") is True
        raw_ak = raw_data.get("account_key")
        if isinstance(raw_ak, str) and _ACCOUNT_KEY_RE.fullmatch(raw_ak):
            account_key = raw_ak
        with _SESSION_LOCK:
            if (
                _SESSION_EPOCH == epoch
                and _DEVICE_SESSION
                and str(_DEVICE_SESSION.get("device_token") or "").strip() == token
            ):
                _CHAT_SYNC_CAPABILITIES = {
                    "auth_mode": "device",
                    "owner": owner,
                    "epoch": epoch,
                    "enabled": chat_cloud_enabled,
                    "authorized": chat_sync_authorized,
                    "readonly": chat_storage_readonly,
                    "account_key": account_key,
                }

    return {
        "connected": True,
        "available": True,
        "relay_active": relay_active,
        "auth_mode": auth_mode,
        "email_masked": str(raw_data.get("email_masked") or session_meta.get("email_masked") or ""),
        "username": str(raw_data.get("username") or session_meta.get("username") or ""),
        "balance_micro": balance_micro,
        "balance_yuan": balance_yuan,
        "alipay_ready": bool(raw_data.get("alipay_ready", True)),
        "site_name": str(raw_data.get("site_name") or "极研"),
        "credit_unit": str(raw_data.get("credit_unit") or "CNY"),
        "merchant_name": str(raw_data.get("merchant_name") or DEFAULT_MERCHANT_NAME),
        "chat_cloud_enabled": chat_cloud_enabled,
        "chat_storage_readonly": chat_storage_readonly,
        "chat_sync_authorized": chat_sync_authorized,
        "account_key": account_key,
    }


@router.get("/products")
def get_urban_draw_products() -> dict[str, Any]:
    """Proxy recharge product catalog from UrbanDraw without following redirects."""
    token, _, _, _, _ = _resolve_active_auth()
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    import httpx

    try:
        resp = _upstream_request("GET", "/api/payment/products", headers=headers, timeout=UPSTREAM_TIMEOUT_SEC)
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail="无法连接极研获取充值档位，请稍后重试") from exc

    if 300 <= resp.status_code < 400:
        raise HTTPException(status_code=502, detail="充值档位接口返回了非预期重定向")
    if resp.status_code >= 400:
        raise HTTPException(
            status_code=502 if resp.status_code >= 500 else resp.status_code,
            detail=_extract_error_message(resp, "获取充值档位失败"),
        )
    data = _strip_secret_fields(_parse_json_dict(resp))
    if not data:
        raise HTTPException(status_code=502, detail="充值档位接口返回格式异常")
    data.setdefault("merchant_name", DEFAULT_MERCHANT_NAME)
    data.setdefault("site_name", "极研")
    return data


@router.get("/text-models")
def get_urban_draw_text_models() -> dict[str, Any]:
    """Return official UrbanDraw text model catalog with per-model thinking tiers (live + fallback)."""
    global _TEXT_MODELS_CACHE

    now = time.monotonic()
    with _TEXT_MODELS_CACHE_LOCK:
        if _TEXT_MODELS_CACHE is not None:
            cached_at, cached_models = _TEXT_MODELS_CACHE
            if (now - cached_at) < _TEXT_MODELS_CACHE_TTL_SEC and cached_models:
                return {
                    "status": "ok",
                    "source": "live",
                    "text_models": copy.deepcopy(cached_models),
                }

    token, _, _, _, _ = _resolve_active_auth()
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    import httpx

    try:
        resp = _upstream_request("GET", "/api/payment/products", headers=headers, timeout=UPSTREAM_TIMEOUT_SEC)
        if resp.status_code == 200:
            raw_data = _strip_secret_fields(_parse_json_dict(resp))
            raw_models = raw_data.get("text_models") if isinstance(raw_data, dict) else None
            if isinstance(raw_models, list):
                normalized: list[dict[str, Any]] = []
                seen_ids: set[str] = set()
                for item in raw_models:
                    clean_item = _normalize_live_text_model_entry(item)
                    if clean_item and clean_item["id"] not in seen_ids:
                        seen_ids.add(clean_item["id"])
                        normalized.append(clean_item)
                if normalized:
                    with _TEXT_MODELS_CACHE_LOCK:
                        _TEXT_MODELS_CACHE = (time.monotonic(), copy.deepcopy(normalized))
                    return {
                        "status": "ok",
                        "source": "live",
                        "text_models": normalized,
                    }
    except (httpx.HTTPError, ValueError) as exc:
        logger.debug("UrbanDraw live text-models fetch fell back to bundled catalog: %s", exc)

    return {
        "status": "ok",
        "source": "fallback",
        "text_models": get_fallback_text_models(),
    }


@router.post("/orders")
def post_urban_draw_order(
    req: CreateUrbanDrawOrderRequest,
    idempotency_key_header: str | None = Header(default=None, alias="Idempotency-Key"),
) -> dict[str, Any]:
    """Create a recharge order on UrbanDraw with Idempotency-Key and strict Alipay URL check."""
    token, _, account_key, session_epoch, _ = _resolve_active_auth()
    if not token:
        raise HTTPException(status_code=401, detail="尚未连接极研账号，请先完成登录")

    idem_key = (idempotency_key_header or req.idempotency_key or "").strip() or f"ud_ord_{uuid.uuid4().hex}"
    body_payload = req.model_dump(exclude_none=True, exclude={"idempotency_key"})
    if not body_payload:
        raise HTTPException(status_code=422, detail="请指定充值档位或充值金额")

    import httpx

    try:
        resp = _upstream_request(
            "POST",
            "/api/payment/create-order",
            headers={
                "Authorization": f"Bearer {token}",
                "Idempotency-Key": idem_key,
                "Content-Type": "application/json",
            },
            json_body=body_payload,
            timeout=UPSTREAM_TIMEOUT_SEC,
        )
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail="无法连接极研创建充值订单，请稍后重试") from exc

    if 300 <= resp.status_code < 400:
        raise HTTPException(status_code=502, detail="创建订单接口返回了非预期重定向")
    if resp.status_code == 429:
        retry_after = str(resp.headers.get("Retry-After") or "5").strip() or "5"
        return JSONResponse(
            status_code=429,
            content={"detail": _extract_error_message(resp, "下单过于频繁，请稍后再试")},
            headers={"Retry-After": retry_after},
        )
    if resp.status_code >= 400:
        raise HTTPException(
            status_code=502 if resp.status_code >= 500 else resp.status_code,
            detail=_extract_error_message(resp, "创建充值订单失败"),
        )

    data = _strip_secret_fields(_parse_json_dict(resp))
    if not data:
        raise HTTPException(status_code=502, detail="创建订单响应格式异常")

    pay_url = str(data.get("pay_url") or data.get("checkout_url") or "").strip()
    if pay_url and not is_trusted_alipay_checkout_url(pay_url):
        logger.warning("Rejected untrusted checkout URL returned by order creation")
        raise HTTPException(
            status_code=502,
            detail="上游返回了不受信任的支付链接，仅允许支付宝官方收银台 (https://openapi.alipay.com/)",
        )
    if pay_url:
        data["pay_url"] = pay_url

    order_no = str(data.get("order_no") or data.get("out_trade_no") or "").strip()
    if order_no:
        data["order_no"] = order_no
        _record_order_owner(order_no, account_key, session_epoch)

    data.setdefault("merchant_name", DEFAULT_MERCHANT_NAME)
    return data


@router.get("/orders/{order_no}")
def get_urban_draw_order_status(order_no: str):
    """Poll UrbanDraw order status with in-flight coalescing, 429 Retry-After forwarding, and account isolation."""
    clean_order_no = (order_no or "").strip()
    if not _ORDER_NO_RE.match(clean_order_no):
        raise HTTPException(status_code=400, detail="无效的订单号格式")

    token, _, account_key, session_epoch, _ = _resolve_active_auth()
    if not token:
        raise HTTPException(status_code=401, detail="尚未连接极研账号")

    with _SESSION_LOCK:
        owner = _ORDER_OWNERS.get(clean_order_no)
    if owner is not None and owner != (account_key, session_epoch):
        raise HTTPException(status_code=404, detail="订单不存在或不属于当前登录账号")

    poll_key = (account_key, session_epoch, clean_order_no)
    is_leader = False
    with _POLL_LOCK:
        flight = _IN_FLIGHT_POLLS.get(poll_key)
        if flight is None:
            flight = _InFlightPoll()
            _IN_FLIGHT_POLLS[poll_key] = flight
            is_leader = True

    if is_leader:
        import httpx

        try:
            resp = _upstream_request(
                "GET",
                f"/api/payment/order-status/{clean_order_no}",
                headers={"Authorization": f"Bearer {token}"},
                timeout=UPSTREAM_TIMEOUT_SEC,
            )
            flight.status_code = resp.status_code
            flight.payload = _strip_secret_fields(_parse_json_dict(resp))
            retry_after = resp.headers.get("Retry-After")
            if retry_after:
                flight.headers["Retry-After"] = str(retry_after).strip()
            if 300 <= resp.status_code < 400:
                flight.error_status = 502
                flight.error_detail = "订单状态接口返回了非预期重定向"
            elif resp.status_code >= 400 and resp.status_code != 429:
                flight.error_status = 502 if resp.status_code >= 500 else resp.status_code
                flight.error_detail = _extract_error_message(resp, "查询订单状态失败")
        except httpx.HTTPError:
            flight.error_status = 502
            flight.error_detail = "无法连接极研查询订单状态，请稍后重试"
        finally:
            with _POLL_LOCK:
                if _IN_FLIGHT_POLLS.get(poll_key) is flight:
                    _IN_FLIGHT_POLLS.pop(poll_key, None)
            flight.event.set()
    else:
        finished = flight.event.wait(timeout=UPSTREAM_TIMEOUT_SEC + 2.0)
        if not finished:
            raise HTTPException(status_code=504, detail="查询订单状态超时，请稍后重试")

    # Verify account has not disconnected or switched while the poll was in flight
    cur_token, _, cur_account_key, cur_epoch, _ = _resolve_active_auth()
    if not cur_token or (cur_account_key, cur_epoch) != (account_key, session_epoch):
        raise HTTPException(status_code=401, detail="极研登录状态已变更，请重新查询")

    if flight.status_code == 429:
        retry_after = flight.headers.get("Retry-After") or "5"
        content = dict(flight.payload) if flight.payload else {"detail": "查询过于频繁，请稍后重试"}
        content.setdefault("retry_after", retry_after)
        return JSONResponse(
            status_code=429,
            content=content,
            headers={"Retry-After": retry_after},
        )

    if flight.error_status:
        raise HTTPException(status_code=flight.error_status, detail=flight.error_detail)

    result = dict(flight.payload)
    result.setdefault("order_no", clean_order_no)
    return result
