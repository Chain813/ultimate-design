"""Gemini Decision 2 (`gemini-decision-2`) HTTP client via httpx (`POST /v1beta/decisions`).

Supports:
1. Explicit gateway override via `UD_DECISION_GATEWAY_URL` (or `DECISION_GATEWAY_URL`)
   with optional `UD_DECISION_PROXY_SECRET` (`X-Relay-Secret`) and `UD_DECISION_API_KEY` /
   `GEMINI_API_KEY` (`x-goog-api-key`).
2. UrbanDraw relay hosts (`draw.239020.xyz`, `draw.jiyan.ink`) via
   `is_urban_draw_relay(base_url)` + `resolve_gemini_api_key_for_url(base_url)` using
   `Authorization: Bearer <ud_dev_|ud_live_>` (no `x-goog-api-key` required).
3. Direct Google Gemini / custom endpoint fallback using manual `GEMINI_API_KEY`
   with `x-goog-api-key`.

Security & reliability invariants:
- Uses `httpx.Client(follow_redirects=False)` so credentials never leak across redirects.
- Never auto-retries failed or rate-limited decision calls.
- Strictly validates `noul`, `choice`, and `score` payloads and probabilities.
- Records sanitized token usage via `src.utils.llm_monitor.record_call`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import logging
import math
import os
import time
from typing import Any
from urllib.parse import urlsplit
import uuid

import httpx

from src.config.user_settings import DEFAULT_SETTINGS, get_effective_setting
from src.engines.gemini_image_engine import (
    DEFAULT_GEMINI_BASE_URL,
    get_configured_gemini_api_key,
    is_urban_draw_relay,
    normalize_gemini_root_url,
    resolve_gemini_api_key_for_url,
)
from src.utils.llm_monitor import metrics_scope, record_call
from src.utils.provider_usage import ProviderUsage, parse_provider_usage

logger = logging.getLogger("ultimateDESIGN.engines.decision_client")

DEFAULT_DECISION_MODEL = "gemini-decision-2"
PROB_SUM_TOLERANCE = 0.02
MAX_QUESTIONS_PER_REQUEST = 1000
MAX_OPTIONS_PER_QUESTION = 255
SUPPORTED_QUESTION_TYPES = frozenset({"noul", "choice", "score"})


class DecisionClientError(RuntimeError):
    """Base error raised for Gemini Decisions API configuration, transport, HTTP, or schema errors."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        code: str = "decision_error",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.details: dict[str, Any] = dict(details or {})


class DecisionConfigError(DecisionClientError):
    """Raised when decision gateway or credentials are missing or invalid."""


class DecisionValidationError(DecisionClientError):
    """Raised when request schema or provider response fails strict decision validation."""


@dataclass(frozen=True, slots=True)
class DecisionGatewayConfig:
    """Resolved decision endpoint and authentication metadata."""

    endpoint: str
    headers: dict[str, str]
    auth_mode: str
    provider: str
    relay_mode: bool
    configured: bool


@dataclass(frozen=True, slots=True)
class DecisionUsage:
    """Validated token usage metadata from a Gemini Decisions API call."""

    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    cached_tokens: int | None = None
    input_tokens_by_modality: dict[str, int] = field(default_factory=dict)
    invalid: bool = False


@dataclass(frozen=True, slots=True)
class DecisionResponse:
    """Validated response payload from `POST /v1beta/decisions`."""

    model: str
    answers: dict[str, dict[str, Any]]
    usage: DecisionUsage
    latency_ms: int
    raw: dict[str, Any] = field(default_factory=dict)


def _is_finite_number(value: Any) -> bool:
    """Return True for int/float values (excluding bool) that are finite."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def normalize_decision_endpoint_url(raw_url: str | None) -> str:
    """Normalize a base or full gateway URL to a validated `.../v1beta/decisions` endpoint."""
    cleaned = str(raw_url or "").strip().rstrip("/")
    if not cleaned:
        raise DecisionConfigError("Decision gateway URL is empty.", code="invalid_gateway_url")

    try:
        parsed = urlsplit(cleaned)
    except ValueError as exc:
        raise DecisionConfigError(f"Invalid decision gateway URL: {exc}", code="invalid_gateway_url") from exc

    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        raise DecisionConfigError("Decision gateway URL must use http:// or https:// with a valid host.", code="invalid_gateway_url")

    if cleaned.endswith("/v1beta/decisions") or cleaned.endswith("/decisions"):
        return cleaned
    if cleaned.endswith("/v1beta") or cleaned.endswith("/v1"):
        return f"{cleaned}/decisions"
    return f"{cleaned}/v1beta/decisions"


def _effective_decision_model(model: str | None = None) -> str:
    explicit = str(model or "").strip()
    if explicit:
        return explicit
    env_model = os.environ.get("UD_DECISION_MODEL", "").strip()
    return env_model or DEFAULT_DECISION_MODEL


def resolve_decision_gateway(
    *,
    gateway_url: str | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
    proxy_secret: str | None = None,
) -> DecisionGatewayConfig:
    """Resolve endpoint URL and auth headers cleanly without leaking UrbanDraw device tokens."""
    explicit_gw = (
        gateway_url
        if gateway_url is not None
        else (os.environ.get("UD_DECISION_GATEWAY_URL", "").strip() or os.environ.get("DECISION_GATEWAY_URL", "").strip())
    )
    if explicit_gw:
        endpoint = normalize_decision_endpoint_url(explicit_gw)
        headers: dict[str, str] = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "UltimateDESIGN-Decisions/1.0",
        }
        secret = (
            proxy_secret.strip()
            if proxy_secret is not None
            else os.environ.get("UD_DECISION_PROXY_SECRET", "").strip()
        )
        if secret:
            headers["X-Relay-Secret"] = secret

        explicit_key = (
            api_key.strip()
            if api_key is not None
            else (os.environ.get("UD_DECISION_API_KEY", "").strip() or get_configured_gemini_api_key())
        )
        if explicit_key:
            headers["x-goog-api-key"] = explicit_key

        relay = is_urban_draw_relay(endpoint)
        return DecisionGatewayConfig(
            endpoint=endpoint,
            headers=headers,
            auth_mode="gateway_override",
            provider="urbandraw" if relay else "compatible",
            relay_mode=relay,
            configured=True,
        )

    raw_base = (
        base_url
        if base_url is not None
        else get_effective_setting("GEMINI_API_BASE_URL", DEFAULT_SETTINGS["GEMINI_API_BASE_URL"])
    )
    target_base = str(raw_base or DEFAULT_GEMINI_BASE_URL).strip() or DEFAULT_GEMINI_BASE_URL
    root_url = normalize_gemini_root_url(target_base)
    endpoint = normalize_decision_endpoint_url(root_url)

    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "UltimateDESIGN-Decisions/1.0",
    }

    if is_urban_draw_relay(target_base):
        resolved_token = api_key.strip() if api_key is not None else resolve_gemini_api_key_for_url(target_base)
        if resolved_token.startswith(("ud_dev_", "ud_live_")):
            headers["Authorization"] = f"Bearer {resolved_token}"
            return DecisionGatewayConfig(
                endpoint=endpoint,
                headers=headers,
                auth_mode="urbandraw_bearer",
                provider="urbandraw",
                relay_mode=True,
                configured=True,
            )
        if resolved_token:
            headers["x-goog-api-key"] = resolved_token
            return DecisionGatewayConfig(
                endpoint=endpoint,
                headers=headers,
                auth_mode="api_key",
                provider="urbandraw",
                relay_mode=True,
                configured=True,
            )
        return DecisionGatewayConfig(
            endpoint=endpoint,
            headers=headers,
            auth_mode="unconfigured",
            provider="urbandraw",
            relay_mode=True,
            configured=False,
        )

    # Non-relay host: strictly never attach ud_dev_ session token; use manual key only.
    manual_key = (
        api_key.strip()
        if api_key is not None
        else (os.environ.get("UD_DECISION_API_KEY", "").strip() or resolve_gemini_api_key_for_url(target_base))
    )
    if not manual_key:
        return DecisionGatewayConfig(
            endpoint=endpoint,
            headers=headers,
            auth_mode="unconfigured",
            provider="gemini" if "generativelanguage.googleapis.com" in endpoint else "compatible",
            relay_mode=False,
            configured=False,
        )

    headers["x-goog-api-key"] = manual_key
    return DecisionGatewayConfig(
        endpoint=endpoint,
        headers=headers,
        auth_mode="api_key",
        provider="gemini" if "generativelanguage.googleapis.com" in endpoint else "compatible",
        relay_mode=False,
        configured=True,
    )


def is_decision_configured(
    *,
    gateway_url: str | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
) -> bool:
    """Return True when a decision gateway or valid Gemini/UrbanDraw credential is ready."""
    try:
        cfg = resolve_decision_gateway(gateway_url=gateway_url, base_url=base_url, api_key=api_key)
    except DecisionConfigError:
        return False
    return cfg.configured


def _validate_request_questions(questions: dict[str, dict[str, Any]]) -> None:
    if not isinstance(questions, dict) or not questions:
        raise DecisionValidationError("`questions` must be a non-empty mapping.", code="invalid_request")
    if len(questions) > MAX_QUESTIONS_PER_REQUEST:
        raise DecisionValidationError(
            f"`questions` exceeds maximum of {MAX_QUESTIONS_PER_REQUEST}.",
            code="invalid_request",
        )

    for qid, spec in questions.items():
        if not isinstance(qid, str) or not qid.strip():
            raise DecisionValidationError("Question ID must be a non-empty string.", code="invalid_request")
        if not isinstance(spec, dict):
            raise DecisionValidationError(f"Question `{qid}` spec must be an object.", code="invalid_request")
        qtype = spec.get("type")
        if qtype not in SUPPORTED_QUESTION_TYPES:
            raise DecisionValidationError(
                f"Question `{qid}` has unsupported type `{qtype}`.",
                code="invalid_request",
            )
        instructions = spec.get("instructions")
        if not isinstance(instructions, str) or not instructions.strip():
            raise DecisionValidationError(
                f"Question `{qid}` requires non-empty `instructions`.",
                code="invalid_request",
            )
        if qtype == "choice":
            criteria = spec.get("criteria")
            if not isinstance(criteria, dict) or not (2 <= len(criteria) <= MAX_OPTIONS_PER_QUESTION):
                raise DecisionValidationError(
                    f"Choice question `{qid}` requires `criteria` dict with 2..{MAX_OPTIONS_PER_QUESTION} entries.",
                    code="invalid_request",
                )
        elif qtype == "score":
            criteria = spec.get("criteria")
            if not isinstance(criteria, (list, tuple)) or not (2 <= len(criteria) <= MAX_OPTIONS_PER_QUESTION):
                raise DecisionValidationError(
                    f"Score question `{qid}` requires `criteria` list with 2..{MAX_OPTIONS_PER_QUESTION} levels.",
                    code="invalid_request",
                )


def _validate_probability_map(
    qid: str,
    probs: Any,
    expected_keys: set[str],
    *,
    tolerance: float = PROB_SUM_TOLERANCE,
) -> dict[str, float]:
    if not isinstance(probs, dict):
        raise DecisionValidationError(f"Question `{qid}` `probabilities` must be a dict.", code="invalid_probabilities")
    if set(probs.keys()) != expected_keys:
        raise DecisionValidationError(
            f"Question `{qid}` `probabilities` keys {sorted(probs.keys())} do not match expected {sorted(expected_keys)}.",
            code="invalid_probabilities",
        )
    normalized: dict[str, float] = {}
    total = 0.0
    for key, val in probs.items():
        if not _is_finite_number(val):
            raise DecisionValidationError(
                f"Question `{qid}` probability for `{key}` is not a finite number.",
                code="invalid_probabilities",
            )
        fval = float(val)
        if not (0.0 <= fval <= 1.0):
            raise DecisionValidationError(
                f"Question `{qid}` probability for `{key}` ({fval}) out of [0, 1].",
                code="invalid_probabilities",
            )
        normalized[key] = fval
        total += fval

    if abs(total - 1.0) > tolerance:
        raise DecisionValidationError(
            f"Question `{qid}` probabilities sum to {total:.6f}, expected ~1.0 (±{tolerance}).",
            code="invalid_probabilities",
        )
    return normalized


def _validate_confidence(qid: str, value: Any) -> float:
    if not _is_finite_number(value):
        raise DecisionValidationError(f"Question `{qid}` `confidence` is not finite.", code="invalid_confidence")
    conf = float(value)
    if not (0.0 <= conf <= 1.0):
        raise DecisionValidationError(
            f"Question `{qid}` `confidence` ({conf}) out of [0, 1].",
            code="invalid_confidence",
        )
    return conf


def validate_decision_answers(
    raw_body: Any,
    expected_questions: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Strictly validate response `answers` against expected question IDs, enums, probabilities, and confidence."""
    if not isinstance(raw_body, dict):
        raise DecisionValidationError("Decisions API response must be a JSON object.", code="invalid_response")
    if raw_body.get("error"):
        raise DecisionValidationError(f"Decisions API returned error payload: {raw_body['error']}", code="api_error")

    answers = raw_body.get("answers")
    if not isinstance(answers, dict):
        raise DecisionValidationError("Decisions API response missing `answers` object.", code="invalid_response")

    expected_ids = set(expected_questions.keys())
    actual_ids = set(answers.keys())
    if actual_ids != expected_ids:
        missing = sorted(expected_ids - actual_ids)
        extra = sorted(actual_ids - expected_ids)
        raise DecisionValidationError(
            f"Response question IDs mismatch (missing={missing}, unexpected={extra}).",
            code="question_id_mismatch",
        )

    validated: dict[str, dict[str, Any]] = {}
    for qid, q_spec in expected_questions.items():
        ans = answers[qid]
        if not isinstance(ans, dict):
            raise DecisionValidationError(f"Answer for `{qid}` must be an object.", code="invalid_answer")

        expected_type = q_spec["type"]
        if ans.get("type") != expected_type:
            raise DecisionValidationError(
                f"Answer `{qid}` type `{ans.get('type')}` does not match expected `{expected_type}`.",
                code="answer_type_mismatch",
            )

        confidence = _validate_confidence(qid, ans.get("confidence"))

        if expected_type == "noul":
            prob = ans.get("noul")
            if not _is_finite_number(prob) or not (0.0 <= float(prob) <= 1.0):
                raise DecisionValidationError(
                    f"Noul answer `{qid}` value `{prob}` must be finite in [0, 1].",
                    code="invalid_noul",
                )
            validated[qid] = {
                "type": "noul",
                "noul": float(prob),
                "confidence": confidence,
            }

        elif expected_type == "choice":
            allowed_choices = {str(k) for k in q_spec["criteria"].keys()}
            chosen = ans.get("choice")
            if not isinstance(chosen, str) or chosen not in allowed_choices:
                raise DecisionValidationError(
                    f"Choice answer `{qid}` selected `{chosen}`, allowed={sorted(allowed_choices)}.",
                    code="invalid_choice",
                )
            probs = _validate_probability_map(qid, ans.get("probabilities"), allowed_choices)
            validated[qid] = {
                "type": "choice",
                "choice": chosen,
                "probabilities": probs,
                "confidence": confidence,
            }

        elif expected_type == "score":
            levels = q_spec["criteria"]
            max_score = float(len(levels) - 1)
            score_val = ans.get("score")
            if not _is_finite_number(score_val) or not (0.0 <= float(score_val) <= max_score):
                raise DecisionValidationError(
                    f"Score answer `{qid}` value `{score_val}` must be finite in [0, {max_score}].",
                    code="invalid_score",
                )
            expected_level_keys = {str(i) for i in range(len(levels))}
            probs = _validate_probability_map(qid, ans.get("probabilities"), expected_level_keys)
            entry: dict[str, Any] = {
                "type": "score",
                "score": float(score_val),
                "probabilities": probs,
                "confidence": confidence,
            }
            if "legend" in ans:
                if not isinstance(ans["legend"], dict):
                    raise DecisionValidationError(f"Score answer `{qid}` `legend` must be a dict.", code="invalid_score")
                entry["legend"] = dict(ans["legend"])
            validated[qid] = entry

    return validated


def _parse_decision_usage(raw_body: dict[str, Any]) -> tuple[DecisionUsage, ProviderUsage | None]:
    provider_usage = parse_provider_usage(raw_body)
    raw_usage = raw_body.get("usage")
    if raw_usage is None:
        raw_usage = raw_body.get("usageMetadata")
    if not isinstance(raw_usage, dict):
        return DecisionUsage(invalid=bool(provider_usage and provider_usage.invalid)), provider_usage

    modality_map: dict[str, int] = {}
    by_mod = raw_usage.get("input_tokens_by_modality")
    if isinstance(by_mod, list):
        for item in by_mod:
            if not isinstance(item, dict):
                continue
            mod = str(item.get("modality") or "").strip().lower()
            tok = item.get("tokens")
            if mod and isinstance(tok, int) and not isinstance(tok, bool) and tok >= 0:
                modality_map[mod] = tok

    cached = raw_usage.get("total_cached_tokens")
    if not (isinstance(cached, int) and not isinstance(cached, bool) and cached >= 0):
        cached = provider_usage.cache_read_tokens if provider_usage else None

    if provider_usage and provider_usage.invalid:
        return DecisionUsage(invalid=True, input_tokens_by_modality=modality_map), provider_usage

    in_tok = provider_usage.input_tokens if provider_usage else None
    out_tok = provider_usage.output_tokens if provider_usage else None
    tot_tok = provider_usage.total_tokens if provider_usage else None
    if tot_tok is None and in_tok is not None and out_tok is not None:
        tot_tok = in_tok + out_tok

    return (
        DecisionUsage(
            input_tokens=in_tok,
            output_tokens=out_tok,
            total_tokens=tot_tok,
            cached_tokens=cached,
            input_tokens_by_modality=modality_map,
            invalid=False,
        ),
        provider_usage,
    )


def _extract_http_error_message(resp: httpx.Response) -> str:
    try:
        body = resp.json()
        if isinstance(body, dict):
            err = body.get("error")
            if isinstance(err, dict) and err.get("message"):
                return str(err["message"]).strip()
            if isinstance(err, str) and err.strip():
                return err.strip()
            for key in ("detail", "message"):
                if body.get(key):
                    return str(body[key]).strip()
    except Exception:
        pass
    return (resp.text or "").strip()[:240]


class DecisionClient:
    """Strict, no-redirect, no-retry httpx client for `POST /v1beta/decisions`."""

    def __init__(
        self,
        *,
        gateway_url: str | None = None,
        base_url: str | None = None,
        api_key: str | None = None,
        proxy_secret: str | None = None,
        model: str | None = None,
        timeout: float = 15.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.gateway_url = gateway_url
        self.base_url = base_url
        self.api_key = api_key
        self.proxy_secret = str(proxy_secret) if proxy_secret is not None else None
        self.model = _effective_decision_model(model)
        self.timeout = float(timeout)
        self.transport = transport

    def resolve_gateway(self) -> DecisionGatewayConfig:
        return resolve_decision_gateway(
            gateway_url=self.gateway_url,
            base_url=self.base_url,
            api_key=self.api_key,
            proxy_secret=self.proxy_secret,
        )

    def decide(
        self,
        *,
        input_data: str | list[dict[str, Any]],
        questions: dict[str, dict[str, Any]],
        model: str | None = None,
        idempotency_key: str | None = None,
    ) -> DecisionResponse:
        """Execute a single-pass decision request and strictly validate all answers."""
        _validate_request_questions(questions)
        if not input_data:
            raise DecisionValidationError("`input_data` must not be empty.", code="invalid_request")

        gateway = self.resolve_gateway()
        if not gateway.configured:
            raise DecisionConfigError(
                "Gemini Decision 2 未配置网关或凭据（请配置 UD_DECISION_GATEWAY_URL、连接 UrbanDraw 或配置 GEMINI_API_KEY）。",
                code="unconfigured",
            )

        target_model = _effective_decision_model(model or self.model)
        headers = dict(gateway.headers)
        if gateway.relay_mode:
            headers["Idempotency-Key"] = idempotency_key or f"dec_{uuid.uuid4().hex}"

        payload: dict[str, Any] = {
            "model": target_model,
            "input": input_data,
            "questions": questions,
        }

        scope = metrics_scope()
        t0 = time.perf_counter()
        outcome = "error"
        provider_usage: ProviderUsage | None = None

        try:
            with httpx.Client(
                follow_redirects=False,
                timeout=self.timeout,
                transport=self.transport,
            ) as client:
                resp = client.post(gateway.endpoint, headers=headers, json=payload)

            latency_ms = int((time.perf_counter() - t0) * 1000)

            if 300 <= resp.status_code < 400:
                raise DecisionClientError(
                    f"Decision endpoint returned unexpected redirect (HTTP {resp.status_code}).",
                    status_code=resp.status_code,
                    code="unexpected_redirect",
                )
            if resp.status_code == 402:
                raise DecisionClientError(
                    _extract_http_error_message(resp) or "账户余额不足，请充值后重试。",
                    status_code=402,
                    code="insufficient_balance",
                )
            if resp.status_code in (401, 403):
                raise DecisionClientError(
                    f"Decision auth failed (HTTP {resp.status_code}): {_extract_http_error_message(resp)}",
                    status_code=resp.status_code,
                    code="auth_error",
                )
            if resp.status_code == 429:
                raise DecisionClientError(
                    f"Decision rate limited (HTTP 429): {_extract_http_error_message(resp)}",
                    status_code=429,
                    code="rate_limit",
                )
            if resp.status_code >= 400:
                raise DecisionClientError(
                    f"Decision HTTP {resp.status_code}: {_extract_http_error_message(resp)}",
                    status_code=resp.status_code,
                    code="http_error",
                )

            try:
                body = resp.json()
            except Exception as exc:
                raise DecisionValidationError("Decision API returned invalid JSON.", code="bad_json") from exc

            answers = validate_decision_answers(body, questions)
            usage, provider_usage = _parse_decision_usage(body)
            outcome = "completed"
            return DecisionResponse(
                model=target_model,
                answers=answers,
                usage=usage,
                latency_ms=latency_ms,
                raw=body,
            )
        except httpx.TimeoutException as exc:
            raise DecisionClientError("Decision API request timed out.", code="timeout") from exc
        except httpx.HTTPError as exc:
            raise DecisionClientError(f"Decision API transport error: {exc}", code="network_error") from exc
        finally:
            try:
                record_call(
                    scope=scope,
                    model=target_model,
                    provider=gateway.provider,
                    streamed=False,
                    latency=time.perf_counter() - t0,
                    input_chars=None,
                    output_chars=0,
                    outcome=outcome,
                    usage=provider_usage,
                )
            except Exception:
                pass
