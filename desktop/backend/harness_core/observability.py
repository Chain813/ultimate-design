"""Structured observability, trace spans, and persistent LLM token/cost ledger in harness-proposals.duckdb.

All persistence shares `_DB_LOCK` and `_DB_CONFIG` from `desktop.backend.harness_sp1.store`
and strictly avoids touching `workspace.duckdb`.
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import json
import logging
import math
from pathlib import Path
from typing import Any
from uuid import uuid4

import duckdb

from desktop.backend.harness_sp1.store import (
    _DB_CONFIG,
    _DB_LOCK,
    _check_ref,
    _db_path,
    _encode,
    _init_tables,
)

HARNESS_LOGGER = logging.getLogger("ultimateDESIGN.harness")

# Transparent CNY per 1M token rate cards (USD->CNY FX = 7.25 for Gemini 4 flagship models)
_USD_TO_CNY_RATE = 7.25

_MODEL_ALIASES: dict[str, str] = {
    "gemini-4-hydrogen": "gemini-helium",
}

_PRICE_CARDS_CNY_PER_M: dict[str, tuple[float, float, float]] = {
    # provider_or_model: (uncached_input_per_m, cache_read_per_m, output_per_m)
    "deepseek": (2.0, 0.5, 8.0),
    "deepseek-chat": (2.0, 0.5, 8.0),
    "deepseek-flash": (2.0, 0.04, 8.0),
    "urbandraw_relay": (1.5 * _USD_TO_CNY_RATE, 0.075 * _USD_TO_CNY_RATE, 7.5 * _USD_TO_CNY_RATE),
    "gemini_direct": (1.5 * _USD_TO_CNY_RATE, 0.075 * _USD_TO_CNY_RATE, 7.5 * _USD_TO_CNY_RATE),
    "gemini-helium": (1.5 * _USD_TO_CNY_RATE, 0.075 * _USD_TO_CNY_RATE, 7.5 * _USD_TO_CNY_RATE),
    "gemini-4-hydrogen": (1.5 * _USD_TO_CNY_RATE, 0.075 * _USD_TO_CNY_RATE, 7.5 * _USD_TO_CNY_RATE),
    "gemini-4-neon": (3.0 * _USD_TO_CNY_RATE, 0.15 * _USD_TO_CNY_RATE, 15.0 * _USD_TO_CNY_RATE),
    "gemini-4-carbon": (4.0 * _USD_TO_CNY_RATE, 0.20 * _USD_TO_CNY_RATE, 20.0 * _USD_TO_CNY_RATE),
    "custom_openai": (2.0, 0.5, 8.0),
    "ollama_local": (0.0, 0.0, 0.0),
}

_REDACTED_LOG_KEYS = frozenset({
    "api_key",
    "authorization",
    "bearer",
    "device_token",
    "access_token",
    "password",
    "secret",
    "private_key",
})


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _opt_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and math.isfinite(float(value)):
        iv = int(value)
        return iv if iv >= 0 else None
    return None


def _sanitize_log_value(key: str, value: Any) -> Any:
    if str(key).lower() in _REDACTED_LOG_KEYS:
        return "[REDACTED]"
    if isinstance(value, dict):
        return {str(k): _sanitize_log_value(str(k), v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize_log_value(key, v) for v in value[:40]]
    if isinstance(value, str) and len(value) > 400:
        return value[:400] + "..."
    return value


def emit_structured_log(
    event: str,
    *,
    level: int = logging.INFO,
    trace_id: str | None = None,
    project_id: str | None = None,
    skill_id: str | None = None,
    **fields: Any,
) -> dict[str, Any]:
    """Emit a single-line structured JSON log record via `ultimateDESIGN.harness` logger."""
    record: dict[str, Any] = {
        "ts": _now_iso(),
        "event": str(event),
        "trace_id": trace_id,
        "project_id": project_id,
        "skill_id": skill_id,
    }
    for k, v in fields.items():
        record[str(k)] = _sanitize_log_value(str(k), v)
    HARNESS_LOGGER.log(level, json.dumps(record, ensure_ascii=False, sort_keys=True, default=str))
    return record


def estimate_llm_cost_cny(
    provider: str,
    model: str | None = None,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    cache_read_tokens: int | None = None,
    *,
    explicit_charged_cny: float | None = None,
) -> float:
    """Estimate transparent RMB cost from real provider token counters (0.0 for local Ollama)."""
    if explicit_charged_cny is not None and math.isfinite(float(explicit_charged_cny)) and float(explicit_charged_cny) >= 0.0:
        return round(float(explicit_charged_cny), 6)
    prov = str(provider or "").strip().lower()
    if prov == "ollama_local":
        return 0.0
    in_tok = _opt_int(input_tokens) or 0
    out_tok = _opt_int(output_tokens) or 0
    cache_tok = _opt_int(cache_read_tokens) or 0
    if in_tok == 0 and out_tok == 0 and cache_tok == 0:
        return 0.0
    model_key = str(model or "").strip().lower()
    if model_key.startswith("models/"):
        model_key = model_key[len("models/"):]
    model_key = _MODEL_ALIASES.get(model_key, model_key)
    in_rate, cache_rate, out_rate = (
        _PRICE_CARDS_CNY_PER_M.get(model_key)
        or _PRICE_CARDS_CNY_PER_M.get(prov)
        or _PRICE_CARDS_CNY_PER_M["deepseek"]
    )
    eff_cache = min(cache_tok, in_tok) if in_tok > 0 else 0
    uncached_in = max(0, in_tok - eff_cache)
    cost = (uncached_in * in_rate + eff_cache * cache_rate + out_tok * out_rate) / 1_000_000.0
    return round(max(0.0, cost), 6)


def _init_observability_tables(db: duckdb.DuckDBPyConnection) -> None:
    _init_tables(db)
    db.execute("""
        CREATE TABLE IF NOT EXISTS llm_usage_ledger (
            project_id VARCHAR NOT NULL,
            call_id VARCHAR NOT NULL,
            trace_id VARCHAR NOT NULL,
            skill_id VARCHAR NOT NULL,
            provider VARCHAR NOT NULL,
            model VARCHAR,
            input_tokens BIGINT,
            output_tokens BIGINT,
            cache_read_tokens BIGINT,
            total_tokens BIGINT,
            estimated_cost_cny DOUBLE NOT NULL,
            latency_ms BIGINT NOT NULL,
            status VARCHAR NOT NULL,
            error_code VARCHAR,
            created_at VARCHAR NOT NULL,
            PRIMARY KEY (project_id, call_id)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS orchestrator_events (
            project_id VARCHAR NOT NULL,
            event_id VARCHAR NOT NULL,
            trace_id VARCHAR NOT NULL,
            run_id VARCHAR,
            step_id VARCHAR,
            event_type VARCHAR NOT NULL,
            level VARCHAR NOT NULL,
            duration_ms BIGINT,
            payload_json VARCHAR NOT NULL,
            created_at VARCHAR NOT NULL,
            PRIMARY KEY (project_id, event_id)
        )
    """)


class UsageLedgerStore:
    """Persists LLM usage/cost ledger entries and orchestrator trace spans in harness-proposals.duckdb."""

    def __init__(self, folder: Path | str, project_id: str):
        self.folder = Path(folder)
        self.project_id = _check_ref(project_id, "INVALID_PROJECT_ID")

    def record_call(
        self,
        *,
        trace_id: str,
        skill_id: str,
        provider: str,
        model: str | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        cache_read_tokens: int | None = None,
        total_tokens: int | None = None,
        estimated_cost_cny: float | None = None,
        latency_ms: int = 0,
        status: str = "ok",
        error_code: str | None = None,
        call_id: str | None = None,
    ) -> dict[str, Any]:
        cid = _check_ref(call_id, "INVALID_CALL_ID") if call_id else f"llm_{uuid4().hex[:12]}"
        tid = str(trace_id or f"tr_{uuid4().hex[:12]}")[:128]
        sid = str(skill_id or "unknown")[:64]
        prov = str(provider or "unknown")[:48]
        mdl = str(model)[:128] if model is not None else None
        in_tok = _opt_int(input_tokens)
        out_tok = _opt_int(output_tokens)
        cache_tok = _opt_int(cache_read_tokens)
        tot_tok = _opt_int(total_tokens)
        if tot_tok is None and in_tok is not None and out_tok is not None:
            tot_tok = in_tok + out_tok
        cost_cny = (
            round(max(0.0, float(estimated_cost_cny)), 6)
            if estimated_cost_cny is not None and math.isfinite(float(estimated_cost_cny))
            else estimate_llm_cost_cny(prov, mdl, in_tok, out_tok, cache_tok)
        )
        lat_ms = max(0, int(round(float(latency_ms or 0))))
        clean_status = str(status or "ok")[:32]
        clean_err = str(error_code)[:80] if error_code else None
        now = _now_iso()

        with _DB_LOCK:
            self.folder.mkdir(parents=True, exist_ok=True)
            with closing(duckdb.connect(str(_db_path(self.folder)), config=_DB_CONFIG)) as db:
                _init_observability_tables(db)
                db.execute(
                    """
                    INSERT OR REPLACE INTO llm_usage_ledger(
                        project_id, call_id, trace_id, skill_id, provider, model,
                        input_tokens, output_tokens, cache_read_tokens, total_tokens,
                        estimated_cost_cny, latency_ms, status, error_code, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        self.project_id,
                        cid,
                        tid,
                        sid,
                        prov,
                        mdl,
                        in_tok,
                        out_tok,
                        cache_tok,
                        tot_tok,
                        cost_cny,
                        lat_ms,
                        clean_status,
                        clean_err,
                        now,
                    ],
                )

        row_dict = {
            "project_id": self.project_id,
            "call_id": cid,
            "trace_id": tid,
            "skill_id": sid,
            "provider": prov,
            "model": mdl,
            "input_tokens": in_tok,
            "output_tokens": out_tok,
            "cache_read_tokens": cache_tok,
            "total_tokens": tot_tok,
            "estimated_cost_cny": cost_cny,
            "latency_ms": lat_ms,
            "status": clean_status,
            "error_code": clean_err,
            "created_at": now,
        }
        emit_structured_log(
            "llm_call",
            level=logging.INFO if clean_status == "ok" else logging.WARNING,
            trace_id=tid,
            project_id=self.project_id,
            skill_id=sid,
            call_id=cid,
            provider=prov,
            model=mdl,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cache_read_tokens=cache_tok,
            total_tokens=tot_tok,
            estimated_cost_cny=cost_cny,
            latency_ms=lat_ms,
            status=clean_status,
            error_code=clean_err,
        )
        return row_dict

    def record_event(
        self,
        *,
        trace_id: str,
        event_type: str,
        run_id: str | None = None,
        step_id: str | None = None,
        level: str = "INFO",
        duration_ms: int | None = None,
        payload: dict[str, Any] | None = None,
        event_id: str | None = None,
    ) -> dict[str, Any]:
        eid = _check_ref(event_id, "INVALID_EVENT_ID") if event_id else f"evt_{uuid4().hex[:12]}"
        tid = str(trace_id or f"tr_{uuid4().hex[:12]}")[:128]
        etype = str(event_type or "trace_span")[:64]
        lvl = str(level or "INFO").upper()[:16]
        dur = max(0, int(round(float(duration_ms)))) if duration_ms is not None else None
        clean_payload = payload if isinstance(payload, dict) else {}
        now = _now_iso()

        with _DB_LOCK:
            self.folder.mkdir(parents=True, exist_ok=True)
            with closing(duckdb.connect(str(_db_path(self.folder)), config=_DB_CONFIG)) as db:
                _init_observability_tables(db)
                db.execute(
                    """
                    INSERT OR REPLACE INTO orchestrator_events(
                        project_id, event_id, trace_id, run_id, step_id,
                        event_type, level, duration_ms, payload_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        self.project_id,
                        eid,
                        tid,
                        run_id,
                        step_id,
                        etype,
                        lvl,
                        dur,
                        _encode(clean_payload),
                        now,
                    ],
                )

        ev = {
            "project_id": self.project_id,
            "event_id": eid,
            "trace_id": tid,
            "run_id": run_id,
            "step_id": step_id,
            "event_type": etype,
            "level": lvl,
            "duration_ms": dur,
            "payload": clean_payload,
            "created_at": now,
        }
        py_level = getattr(logging, lvl, logging.INFO)
        emit_structured_log(
            etype,
            level=py_level,
            trace_id=tid,
            project_id=self.project_id,
            skill_id=str(clean_payload.get("skill_id")) if clean_payload.get("skill_id") else None,
            event_id=eid,
            run_id=run_id,
            step_id=step_id,
            duration_ms=dur,
            payload=clean_payload,
        )
        return ev

    def list_calls(
        self,
        *,
        limit: int = 50,
        trace_id: str | None = None,
        skill_id: str | None = None,
        provider: str | None = None,
    ) -> list[dict[str, Any]]:
        cap = max(1, min(200, int(limit)))
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return []
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_observability_tables(db)
                clauses = ["project_id = ?"]
                params: list[Any] = [self.project_id]
                if trace_id:
                    clauses.append("trace_id = ?")
                    params.append(trace_id)
                if skill_id:
                    clauses.append("skill_id = ?")
                    params.append(skill_id)
                if provider:
                    clauses.append("provider = ?")
                    params.append(provider)
                params.append(cap)
                rows = db.execute(
                    f"""
                    SELECT call_id, trace_id, skill_id, provider, model,
                           input_tokens, output_tokens, cache_read_tokens, total_tokens,
                           estimated_cost_cny, latency_ms, status, error_code, created_at
                    FROM llm_usage_ledger
                    WHERE {' AND '.join(clauses)}
                    ORDER BY created_at DESC, call_id DESC
                    LIMIT ?
                    """,
                    params,
                ).fetchall()
                return [
                    {
                        "call_id": r[0],
                        "trace_id": r[1],
                        "skill_id": r[2],
                        "provider": r[3],
                        "model": r[4],
                        "input_tokens": int(r[5]) if r[5] is not None else None,
                        "output_tokens": int(r[6]) if r[6] is not None else None,
                        "cache_read_tokens": int(r[7]) if r[7] is not None else None,
                        "total_tokens": int(r[8]) if r[8] is not None else None,
                        "estimated_cost_cny": round(float(r[9] or 0.0), 6),
                        "latency_ms": int(r[10] or 0),
                        "status": r[11],
                        "error_code": r[12],
                        "created_at": r[13],
                    }
                    for r in rows
                ]

    def list_events(
        self,
        *,
        limit: int = 50,
        trace_id: str | None = None,
        run_id: str | None = None,
    ) -> list[dict[str, Any]]:
        cap = max(1, min(300, int(limit)))
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return []
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_observability_tables(db)
                clauses = ["project_id = ?"]
                params: list[Any] = [self.project_id]
                if trace_id:
                    clauses.append("trace_id = ?")
                    params.append(trace_id)
                if run_id:
                    clauses.append("run_id = ?")
                    params.append(run_id)
                params.append(cap)
                rows = db.execute(
                    f"""
                    SELECT event_id, trace_id, run_id, step_id, event_type,
                           level, duration_ms, payload_json, created_at
                    FROM orchestrator_events
                    WHERE {' AND '.join(clauses)}
                    ORDER BY created_at DESC, event_id DESC
                    LIMIT ?
                    """,
                    params,
                ).fetchall()
                return [
                    {
                        "event_id": r[0],
                        "trace_id": r[1],
                        "run_id": r[2],
                        "step_id": r[3],
                        "event_type": r[4],
                        "level": r[5],
                        "duration_ms": int(r[6]) if r[6] is not None else None,
                        "payload": json.loads(r[7]),
                        "created_at": r[8],
                    }
                    for r in rows
                ]

    def summary(self, *, limit_calls: int = 30, limit_events: int = 30) -> dict[str, Any]:
        """Return aggregate token/cost summary, per-skill & per-provider breakdowns, and recent trace events."""
        cap_calls = max(1, min(200, int(limit_calls)))
        cap_events = max(1, min(200, int(limit_events)))
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return {
                    "project_id": self.project_id,
                    "total_calls": 0,
                    "ok_calls": 0,
                    "error_calls": 0,
                    "total_input_tokens": 0,
                    "total_output_tokens": 0,
                    "total_cache_read_tokens": 0,
                    "total_tokens": 0,
                    "total_estimated_cost_cny": 0.0,
                    "avg_latency_ms": None,
                    "by_skill": {},
                    "by_provider": {},
                    "recent_calls": [],
                    "recent_events": [],
                }
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_observability_tables(db)
                agg = db.execute(
                    """
                    SELECT COUNT(*),
                           SUM(CASE WHEN status = 'ok' THEN 1 ELSE 0 END),
                           SUM(CASE WHEN status != 'ok' THEN 1 ELSE 0 END),
                           COALESCE(SUM(input_tokens), 0),
                           COALESCE(SUM(output_tokens), 0),
                           COALESCE(SUM(cache_read_tokens), 0),
                           COALESCE(SUM(total_tokens), 0),
                           COALESCE(SUM(estimated_cost_cny), 0.0),
                           AVG(latency_ms)
                    FROM llm_usage_ledger
                    WHERE project_id = ?
                    """,
                    [self.project_id],
                ).fetchone()

                by_skill: dict[str, dict[str, Any]] = {}
                for r in db.execute(
                    """
                    SELECT skill_id, COUNT(*),
                           SUM(CASE WHEN status != 'ok' THEN 1 ELSE 0 END),
                           COALESCE(SUM(input_tokens), 0),
                           COALESCE(SUM(output_tokens), 0),
                           COALESCE(SUM(total_tokens), 0),
                           COALESCE(SUM(estimated_cost_cny), 0.0),
                           AVG(latency_ms)
                    FROM llm_usage_ledger
                    WHERE project_id = ?
                    GROUP BY skill_id
                    ORDER BY skill_id ASC
                    """,
                    [self.project_id],
                ).fetchall():
                    by_skill[str(r[0])] = {
                        "calls": int(r[1] or 0),
                        "error_calls": int(r[2] or 0),
                        "input_tokens": int(r[3] or 0),
                        "output_tokens": int(r[4] or 0),
                        "total_tokens": int(r[5] or 0),
                        "estimated_cost_cny": round(float(r[6] or 0.0), 6),
                        "avg_latency_ms": round(float(r[7]), 2) if r[7] is not None else None,
                    }

                by_provider: dict[str, dict[str, Any]] = {}
                for r in db.execute(
                    """
                    SELECT provider, COUNT(*),
                           SUM(CASE WHEN status != 'ok' THEN 1 ELSE 0 END),
                           COALESCE(SUM(input_tokens), 0),
                           COALESCE(SUM(output_tokens), 0),
                           COALESCE(SUM(total_tokens), 0),
                           COALESCE(SUM(estimated_cost_cny), 0.0),
                           AVG(latency_ms)
                    FROM llm_usage_ledger
                    WHERE project_id = ?
                    GROUP BY provider
                    ORDER BY provider ASC
                    """,
                    [self.project_id],
                ).fetchall():
                    by_provider[str(r[0])] = {
                        "calls": int(r[1] or 0),
                        "error_calls": int(r[2] or 0),
                        "input_tokens": int(r[3] or 0),
                        "output_tokens": int(r[4] or 0),
                        "total_tokens": int(r[5] or 0),
                        "estimated_cost_cny": round(float(r[6] or 0.0), 6),
                        "avg_latency_ms": round(float(r[7]), 2) if r[7] is not None else None,
                    }

        recent_calls = self.list_calls(limit=cap_calls)
        recent_events = self.list_events(limit=cap_events)
        total_calls = int(agg[0] or 0) if agg else 0
        return {
            "project_id": self.project_id,
            "total_calls": total_calls,
            "ok_calls": int(agg[1] or 0) if agg else 0,
            "error_calls": int(agg[2] or 0) if agg else 0,
            "total_input_tokens": int(agg[3] or 0) if agg else 0,
            "total_output_tokens": int(agg[4] or 0) if agg else 0,
            "total_cache_read_tokens": int(agg[5] or 0) if agg else 0,
            "total_tokens": int(agg[6] or 0) if agg else 0,
            "total_estimated_cost_cny": round(float(agg[7] or 0.0), 6) if agg else 0.0,
            "avg_latency_ms": round(float(agg[8]), 2) if (agg and agg[8] is not None) else None,
            "by_skill": by_skill,
            "by_provider": by_provider,
            "recent_calls": recent_calls,
            "recent_events": recent_events,
        }
