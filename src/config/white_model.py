"""Finite, bounded render settings shared by the SQL query and raster renderer."""
import math
import os


def _read(name: str, default: float, minimum: float, maximum: float) -> float:
    try:
        value = float(os.environ.get(name, default))
    except (TypeError, ValueError, OverflowError):
        return default
    return value if math.isfinite(value) and minimum <= value <= maximum else default


def _settings(prefix: str, defaults: tuple[float, float, float], lo: float, hi: float) -> dict[str, float]:
    return {k: _read(prefix + k.upper(), v, lo, hi)
            for k, v in zip(("all", "plot", "bbox"), defaults, strict=True)}


CONTEXT_PAD_RATIO = _settings("UD_CONTEXT_PAD_", (0.38, 0.9, 0.9), 0, 8)
WM_FILL_FRAC = _settings("UD_WM_FILL_", (0.80, 0.52, 0.56), 0.05, 1)
WM_PLAN_PAD = _settings("UD_WM_PLAN_PAD_", (0.055, 0.45, 0.40), 0, 4)
