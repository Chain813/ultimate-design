"""Strict, cost-independent accounting of counters reported by one provider response."""

from __future__ import annotations

from dataclasses import dataclass

MAX_COUNTER = 2**53 - 1  # JSON integers must still be exact in the desktop renderer.
MODALITIES = ("TEXT", "IMAGE", "VIDEO", "AUDIO", "DOCUMENT")


@dataclass(frozen=True, slots=True)
class ProviderUsage:
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    thought_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_write_tokens: int | None = None
    uncached_tokens: int | None = None
    derived_uncached: bool = False
    cache_by_modality: tuple[tuple[str, int], ...] = ()
    invalid: bool = False


def _object(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _counter(*aliases: object) -> int | None:
    """Aliases describe one field, not additive counters. Omission isn't a measured zero."""
    result = None
    for value in aliases:
        if value is None:
            continue
        if (type(value) not in (int, float) or not 0 <= value <= MAX_COUNTER or
                int(value) != value or (result is not None and value != result)):
            raise ValueError
        result = int(value)
    return result


def parse_provider_usage(body: object, *, native: bool = False) -> ProviderUsage | None:
    """Read numeric fields only. Return no content, identifiers, labels, estimates or rate claims."""
    obj = _object(body)
    raw, meta = obj.get("usage"), obj.get("usageMetadata")
    if raw is None and meta is None and not (native and ("prompt_eval_count" in obj or "eval_count" in obj)):
        return None
    if any(x is not None and not isinstance(x, dict) for x in (raw, meta)):
        return ProviderUsage(invalid=True)
    u, m = _object(raw), _object(meta)
    details = _object(u.get("prompt_tokens_details"))
    inputs = _object(u.get("input_tokens_details"))
    try:
        prompt = _counter(u.get("prompt_tokens"), u.get("input_tokens"), u.get("total_input_tokens"),
                          m.get("promptTokenCount"), obj.get("prompt_eval_count") if native else None)
        output = _counter(u.get("completion_tokens"), u.get("output_tokens"), u.get("total_output_tokens"),
                          m.get("candidatesTokenCount"), obj.get("eval_count") if native else None)
        total = _counter(u.get("total_tokens"), m.get("totalTokenCount"))
        if total is not None and max(prompt or 0, output or 0) > total:
            raise ValueError
        thought = _counter(_object(u.get("completion_tokens_details")).get("reasoning_tokens"),
                           u.get("reasoning_tokens"), u.get("thought_tokens"),
                           u.get("total_thought_tokens"), m.get("thoughtsTokenCount"))
        read = _counter(u.get("prompt_cache_hit_tokens"), u.get("cached_tokens"),
                        details.get("cached_tokens"), inputs.get("cached_tokens"),
                        m.get("cachedContentTokenCount"))
        write = _counter(u.get("cache_creation_input_tokens"), u.get("cache_write_tokens"),
                         details.get("cache_write_tokens"), inputs.get("cache_write_tokens"))
        miss = _counter(u.get("prompt_cache_miss_tokens"))
        parts = m.get("cacheTokensDetails")
        by_modality = {}
        if parts is not None:
            if not isinstance(parts, list) or len(parts) > len(MODALITIES):
                raise ValueError
            for item in parts:
                kind = _object(item).get("modality")
                number = _counter(_object(item).get("tokenCount"))
                if kind not in MODALITIES or kind in by_modality or number is None:
                    raise ValueError
                by_modality[kind] = number
            # A breakdown never manufactures a total and never gets added to an existing total.
            if by_modality and read is not None and sum(by_modality.values()) != read:
                raise ValueError
        derived = False
        if prompt is not None:
            known = sum(n for n in (read, write, miss) if n is not None)
            if known > prompt or sum(by_modality.values()) > prompt:
                raise ValueError
            if read is not None and write is not None:
                if miss is None:
                    miss = prompt - read - write
                    derived = True
                elif known != prompt:
                    raise ValueError
        return ProviderUsage(prompt, output, total, thought, read, write, miss, derived, tuple(by_modality.items()))
    except ValueError:
        return ProviderUsage(invalid=True)
