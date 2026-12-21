"""Process-local LLM diagnostics. No customer content, account data, disk log or cross-project fallback."""

from __future__ import annotations

from collections import defaultdict, deque
from copy import deepcopy
from dataclasses import asdict
from threading import RLock
import time

from src.core.runtime_adapter import (
    bind_project, get_active_project_id, get_bound_project_id, get_state, is_streamlit_runtime, set_state,
)
from src.utils.provider_usage import MAX_COUNTER, MODALITIES, ProviderUsage

_LIMIT = 100
_SCOPE_KEY = "_llm_numeric_window"
_WINDOW: deque = deque(maxlen=_LIMIT)
_LOCK = RLock()
_MODELS = ("deepseek-chat", "deepseek-reasoner", "deepseek-v4-pro", "deepseek-v4-flash",
           "deepseek-flash", "gemini-helium", "gemini-4-hydrogen", "gemini-4-neon", "gemini-4-carbon")
_PROVIDERS = ("urbandraw", "ollama", "deepseek", "openai", "gemini", "compatible")
_FIELDS = ("input_tokens", "output_tokens", "total_tokens", "thought_tokens", "cache_read_tokens",
           "cache_write_tokens", "uncached_tokens")


def metrics_scope() -> tuple:
    """Capture opaque scope at submission, before a stream or background task can outlive its project."""
    with _LOCK:
        session = None
        if not get_bound_project_id() and is_streamlit_runtime():
            import streamlit as st
            session = st.session_state.setdefault(_SCOPE_KEY, object())
        with bind_project(get_active_project_id()):
            marker = get_state(_SCOPE_KEY)
            if type(marker) is not object:
                marker = object()
                set_state(_SCOPE_KEY, marker)
        return marker, session


def record_call(*, scope: tuple, model: str, provider: str, streamed: bool, latency: float,
                input_chars: int | None, output_chars: int, outcome: str,
                usage: ProviderUsage | None = None, ttft_ms: int | None = None) -> None:
    """Only immutable numeric measurements and enum labels cross the adapter boundary."""
    complete = outcome == "completed"
    observed = usage if complete and usage is not None else ProviderUsage()
    counts = asdict(observed)
    counts["cache_by_modality"] = dict(observed.cache_by_modality)
    any_signal = any(counts[k] is not None for k in _FIELDS) or bool(observed.cache_by_modality)
    row = {
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "model": model if model in _MODELS else "other",
        "provider": provider if provider in _PROVIDERS else "compatible",
        "modality": "text" if input_chars is not None else "multimodal",
        "stream": streamed,
        "outcome": outcome if outcome in ("completed", "error") else "incomplete",
        "latency_sec": round(max(latency, 0), 3),
        "ttft_ms": ttft_ms if complete and streamed else None,
        "token_basis": "unavailable",
        "usage_source": "invalid" if observed.invalid else "reported" if any_signal else "unknown",
        "observed": counts,
    }
    if complete and input_chars is not None:
        # Legacy keys stay estimates for existing clients; never substitute them into observed fields.
        prompt, output = int(input_chars * 0.8) + 10, int(output_chars * 0.8) + 5
        row.update(token_basis="estimated", prompt_tokens=prompt, completion_tokens=output,
                   total_tokens=prompt + output)
        if row["usage_source"] == "unknown":
            row["usage_source"] = "estimated_only"
    with _LOCK:
        _WINDOW.append((scope, row))


def log_llm_call(model: str, system_prompt: str, prompt: str, response: str, latency: float):
    """Compatibility for older callers. Keep only lengths, never caller content."""
    record_call(scope=metrics_scope(), model=model, provider="compatible", streamed=False, latency=latency,
                input_chars=len(system_prompt or "") + len(prompt or ""), output_chars=len(response or ""),
                outcome="completed" if response else "error")


def get_llm_metrics() -> list[dict]:
    scope = metrics_scope()
    with _LOCK:
        return [deepcopy(row) for owner, row in _WINDOW if owner == scope]


def _total(values: list[int]) -> int | None:
    total = sum(values)
    return total if values and total <= MAX_COUNTER else None


def _aggregate(rows: list[dict]) -> dict:
    data = [r["observed"] for r in rows]
    samples = {k: [d[k] for d in data if d[k] is not None] for k in _FIELDS}
    pairs = [(d["input_tokens"], d["cache_read_tokens"]) for d in data
             if d["input_tokens"] is not None and d["cache_read_tokens"] is not None]
    inputs, reads = _total([p for p, _ in pairs]), _total([r for _, r in pairs])
    ttft = [r["ttft_ms"] for r in rows if r["ttft_ms"] is not None]
    completed = sum(r["outcome"] == "completed" for r in rows)
    return {
        "calls": len(rows),
        "completed_calls": completed,
        "paired_coverage": len(pairs) / completed if completed else None,
        "incomplete_calls": sum(r["outcome"] == "incomplete" for r in rows),
        "error_calls": sum(r["outcome"] == "error" for r in rows),
        "observed_calls": sum(r["usage_source"] == "reported" for r in rows),
        "estimated_only_calls": sum(r["usage_source"] == "estimated_only" for r in rows),
        "invalid_calls": sum(r["usage_source"] == "invalid" for r in rows),
        "derived_uncached_calls": sum(d["derived_uncached"] for d in data),
        "samples": {k: len(v) for k, v in samples.items()},
        **{k: _total(v) for k, v in samples.items()},
        "cache_by_modality": {
            k: _total([d["cache_by_modality"][k] for d in data if k in d["cache_by_modality"]])
            for k in MODALITIES
        },
        "paired_calls": len(pairs), "paired_input_tokens": inputs, "paired_read_tokens": reads,
        "cache_hit_rate": reads / inputs if inputs and reads is not None else None,
        "ttft_samples": len(ttft), "avg_ttft_ms": round(sum(ttft) / len(ttft), 1) if ttft else None,
    }


def summarize_usage(rows: list[dict]) -> dict:
    """Rates use precisely the same paired input and cache-read samples, never the whole window."""
    groups = defaultdict(list)
    for r in rows:
        groups[(r["provider"], r["model"], r["modality"])].append(r)
    return {
        "scope": "current_project_process", "window_limit": _LIMIT,
        **_aggregate(rows),
        "per_model": [
            {"provider": p, "model": m, "modality": kind, **_aggregate(group)}
            for (p, m, kind), group in sorted(groups.items())
        ],
    }
