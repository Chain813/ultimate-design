"""Automated contract-drift, UI hygiene, and credential-isolation gates.

Checks:
1. Internal parity across `src/engines/llm_engine.py`, `desktop/backend/harness_r0/provider.py`,
   `desktop/backend/harness_core/gateway.py`, and `desktop/frontend/src/utils/textModelCatalog.ts`.
2. Optional parity against sibling `../urban-draw/schema/catalog-snapshot.json` when present.
3. Static UI hygiene: zero stale `"4 档可选"` or UI-facing `"gemini-4-hydrogen"` in SettingsSheet,
   and zero bare `tok` display unit strings across `desktop/frontend/src`.
4. Credential & provider isolation matrix across `resolve_llm_api_key_for_url`,
   `test_llm_connectivity`, `test_image_connectivity`, and `resolve_agent_provider("auto", model=...)`,
   plus L5-A `ollama_local` exclusion.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any
from unittest.mock import patch
from urllib.parse import urlsplit

import pytest

from desktop.backend.harness_core import gateway
from desktop.backend.harness_r0 import provider as r0_provider
from desktop.backend.routers import system as sys_router, urban_draw
from src.engines import llm_engine

REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_SRC = REPO_ROOT / "desktop" / "frontend" / "src"
TS_CATALOG_PATH = FRONTEND_SRC / "utils" / "textModelCatalog.ts"
SETTINGS_SHEET_PATH = FRONTEND_SRC / "components" / "shell" / "SettingsSheet.tsx"
ARTIFACT_SECURITY_PATH = FRONTEND_SRC / "components" / "shell" / "artifactSecurity.ts"
SIBLING_SNAPSHOT_PATH = REPO_ROOT.parent / "urban-draw" / "schema" / "catalog-snapshot.json"


def _synth_cred(prefix: str, suffix: str) -> str:
    return f"{prefix}_demo_{suffix}"


def _extract_balanced_block(text: str, open_idx: int, open_ch: str, close_ch: str) -> str:
    depth = 0
    in_str: str | None = None
    escaped = False
    for idx in range(open_idx, len(text)):
        ch = text[idx]
        if in_str is not None:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == in_str:
                in_str = None
            continue
        if ch in ('"', "'", "`"):
            in_str = ch
            continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return text[open_idx : idx + 1]
    raise AssertionError(f"Unbalanced {open_ch}{close_ch} starting at offset {open_idx}")


def _parse_ts_fallback_text_models(ts_text: str) -> list[dict[str, Any]]:
    anchor = "export const FALLBACK_TEXT_MODELS"
    pos = ts_text.find(anchor)
    assert pos >= 0, "FALLBACK_TEXT_MODELS not found in textModelCatalog.ts"
    eq_idx = ts_text.index("=", pos)
    arr_start = ts_text.index("[", eq_idx)
    arr_body = _extract_balanced_block(ts_text, arr_start, "[", "]")

    models: list[dict[str, Any]] = []
    idx = 1
    while idx < len(arr_body) - 1:
        obj_start = arr_body.find("{", idx)
        if obj_start < 0:
            break
        obj_text = _extract_balanced_block(arr_body, obj_start, "{", "}")
        idx = obj_start + len(obj_text)

        def _str_field(name: str, *, allow_null: bool = False) -> str | None:
            m = re.search(rf"\b{name}:\s*(?:\"([^\"]*)\"|'([^']*)'|(null))", obj_text)
            assert m, f"Missing field `{name}` in TS FALLBACK_TEXT_MODELS entry"
            if m.group(3) == "null":
                assert allow_null, f"Unexpected null for `{name}`"
                return None
            return m.group(1) if m.group(1) is not None else m.group(2)

        model_id = _str_field("id")
        provider = _str_field("provider")
        thinking_control = _str_field("thinking_control", allow_null=True)
        default_thinking_level = _str_field("default_thinking_level", allow_null=True)

        lv_pos = obj_text.find("thinking_levels:")
        assert lv_pos >= 0, f"Missing thinking_levels for {model_id}"
        lv_slice = obj_text[lv_pos:]

        helper_m = re.search(
            r"buildGeminiThinkingLevels\s*\(\s*\[([^\]]*)\]",
            lv_slice,
            re.DOTALL,
        )
        if helper_m:
            levels = re.findall(r"[\"']([^\"']+)[\"']", helper_m.group(1))
        else:
            bracket_start = lv_slice.index("[")
            levels_block = _extract_balanced_block(lv_slice, bracket_start, "[", "]")
            levels = re.findall(r"\bvalue:\s*[\"']([^\"']+)[\"']", levels_block)

        models.append(
            {
                "id": model_id,
                "provider": provider,
                "thinking_control": thinking_control,
                "default_thinking_level": default_thinking_level,
                "thinking_levels": levels,
            }
        )

    assert models, "Parsed zero models from TS FALLBACK_TEXT_MODELS"
    return models


def _parse_ts_aliases(ts_text: str) -> dict[str, str]:
    anchor = "export const TEXT_MODEL_ALIASES"
    pos = ts_text.find(anchor)
    assert pos >= 0, "TEXT_MODEL_ALIASES not found in textModelCatalog.ts"
    obj_start = ts_text.index("{", ts_text.index("=", pos))
    obj_text = _extract_balanced_block(ts_text, obj_start, "{", "}")
    return dict(re.findall(r"[\"']([^\"']+)[\"']\s*:\s*[\"']([^\"']+)[\"']", obj_text))


def _normalize_model_spec(raw: dict[str, Any]) -> dict[str, Any]:
    raw_levels = raw.get("thinking_levels") or []
    levels = [
        str(item["value"] if isinstance(item, dict) else item).strip().lower()
        for item in raw_levels
    ]
    return {
        "id": str(raw["id"]).strip(),
        "provider": str(raw["provider"]).strip().lower(),
        "thinking_control": (
            str(raw["thinking_control"]).strip().lower()
            if raw.get("thinking_control") is not None
            else None
        ),
        "default_thinking_level": (
            str(raw["default_thinking_level"]).strip().lower()
            if raw.get("default_thinking_level") is not None
            else None
        ),
        "thinking_levels": levels,
    }


@pytest.fixture(autouse=True)
def _clean_urban_draw_session():
    urban_draw.clear_urban_draw_session(reset_orders=True)
    yield
    urban_draw.clear_urban_draw_session(reset_orders=True)


def test_internal_text_model_catalog_parity() -> None:
    py_models = {m["id"]: _normalize_model_spec(m) for m in llm_engine.FALLBACK_TEXT_MODELS}
    ts_text = TS_CATALOG_PATH.read_text(encoding="utf-8")
    ts_models = {m["id"]: _normalize_model_spec(m) for m in _parse_ts_fallback_text_models(ts_text)}

    assert len(py_models) == len(llm_engine.FALLBACK_TEXT_MODELS), "Duplicate IDs in llm_engine.FALLBACK_TEXT_MODELS"
    assert len(ts_models) == len(_parse_ts_fallback_text_models(ts_text)), "Duplicate IDs in TS FALLBACK_TEXT_MODELS"
    assert set(py_models) == set(ts_models)

    for model_id in sorted(py_models):
        assert py_models[model_id] == ts_models[model_id], f"Catalog drift on {model_id}"

    # Verify provider.py _RELAY_MODELS and llm_engine.URBANDRAW_TEXT_MODELS stay synced
    assert set(r0_provider._RELAY_MODELS) == set(llm_engine.URBANDRAW_TEXT_MODELS)
    canonical_ids = set(py_models)
    relay_non_canonical = set(r0_provider._RELAY_MODELS) - canonical_ids
    assert relay_non_canonical <= set(r0_provider._RELAY_MODEL_ALIASES), (
        f"Unknown non-canonical entries in _RELAY_MODELS: {relay_non_canonical}"
    )

    # Alias maps match across llm_engine, provider.py, gateway.py, and TS catalog
    ts_aliases = _parse_ts_aliases(ts_text)
    assert dict(llm_engine.TEXT_MODEL_ALIASES) == dict(r0_provider._RELAY_MODEL_ALIASES)
    assert dict(llm_engine.TEXT_MODEL_ALIASES) == dict(gateway.GEMINI_MODEL_ALIASES)
    assert dict(llm_engine.TEXT_MODEL_ALIASES) == ts_aliases

    # Gateway Gemini model list matches Gemini entries in canonical catalog
    py_gemini_ids = {mid for mid, spec in py_models.items() if spec["provider"] == "gemini"}
    assert set(gateway.GEMINI_AGENT_MODELS) == py_gemini_ids


def test_sibling_urbandraw_catalog_snapshot_parity_when_present() -> None:
    if not SIBLING_SNAPSHOT_PATH.is_file():
        pytest.skip(f"Sibling snapshot not present at {SIBLING_SNAPSHOT_PATH}")

    snapshot = json.loads(SIBLING_SNAPSHOT_PATH.read_text(encoding="utf-8"))
    raw_text_models = snapshot.get("text_models")
    assert isinstance(raw_text_models, list) and raw_text_models, "Snapshot missing text_models list"

    snap_models = {m["id"]: _normalize_model_spec(m) for m in raw_text_models}
    py_models = {m["id"]: _normalize_model_spec(m) for m in llm_engine.FALLBACK_TEXT_MODELS}
    ts_models = {
        m["id"]: _normalize_model_spec(m)
        for m in _parse_ts_fallback_text_models(TS_CATALOG_PATH.read_text(encoding="utf-8"))
    }

    assert set(py_models) == set(snap_models), "llm_engine.py model IDs differ from catalog-snapshot.json"
    assert set(ts_models) == set(snap_models), "textModelCatalog.ts model IDs differ from catalog-snapshot.json"

    for model_id, expected in sorted(snap_models.items()):
        assert py_models[model_id] == expected, f"llm_engine.py drift vs snapshot on {model_id}"
        assert ts_models[model_id] == expected, f"textModelCatalog.ts drift vs snapshot on {model_id}"


def test_frontend_static_hygiene_and_sandbox_invariant() -> None:
    settings_text = SETTINGS_SHEET_PATH.read_text(encoding="utf-8")
    assert "4 档可选" not in settings_text, "Stale '4 档可选' label found in SettingsSheet.tsx"
    assert "gemini-4-hydrogen" not in settings_text, "Stale 'gemini-4-hydrogen' reference found in SettingsSheet.tsx"

    # Assert zero bare `\btok\b` UI display unit strings across desktop/frontend/src
    # (allow variable identifier `tok` and the explicit `normalizeLegacyTokUnit` regex line).
    string_lit_re = re.compile(r"(?:\"([^\"\\]*(?:\\.[^\"\\]*)*)\"|'([^'\\]*(?:\\.[^'\\]*)*)'|`([^`\\]*(?:\\.[^`\\]*)*)`)")
    tok_unit_re = re.compile(r"(?:\d\s*tok\b|\btok\s*/|\btok\b)", re.IGNORECASE)
    violations: list[str] = []

    for path in sorted(FRONTEND_SRC.rglob("*")):
        if not path.is_file() or path.suffix not in {".ts", ".tsx", ".js", ".jsx", ".css"}:
            continue
        rel = path.relative_to(REPO_ROOT).as_posix()
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if rel.endswith("utils/textModelCatalog.ts") and "normalizeLegacyTokUnit" in line:
                continue
            if rel.endswith("utils/textModelCatalog.ts") and re.search(r"\\s\*tok\\b", line):
                continue
            # Skip comments when checking code literals
            stripped = line.strip()
            if stripped.startswith("//") or stripped.startswith("*"):
                continue
            for m in string_lit_re.finditer(line):
                literal = next(g for g in m.groups() if g is not None)
                if re.search(r"\btok\b", literal, re.IGNORECASE) and tok_unit_re.search(literal):
                    violations.append(f"{rel}:{lineno}: {literal!r}")
            # Also catch raw JSX text between `>` and `<`
            for jsx_m in re.finditer(r">([^<>{}]+)<", line):
                text_seg = jsx_m.group(1)
                if re.search(r"\btok\b", text_seg, re.IGNORECASE):
                    violations.append(f"{rel}:{lineno}: JSX {text_seg.strip()!r}")

    assert not violations, "Bare `tok` UI unit strings found:\n" + "\n".join(violations)

    # Sandbox invariant: allow-scripts allow-forms, NEVER allow-same-origin
    sec_text = ARTIFACT_SECURITY_PATH.read_text(encoding="utf-8")
    sandbox_m = re.search(r'export\s+const\s+ARTIFACT_IFRAME_SANDBOX\s*=\s*"([^"]+)"', sec_text)
    assert sandbox_m, "ARTIFACT_IFRAME_SANDBOX constant not found"
    assert sandbox_m.group(1) == "allow-scripts allow-forms"
    assert "allow-same-origin" not in sandbox_m.group(1)


def test_credential_isolation_and_provider_routing_matrix(monkeypatch) -> None:
    import requests

    from src.config import user_settings

    ds_key = _synth_cred("ds_env", "direct_key")
    gem_key = _synth_cred("g_env", "direct_key")
    ud_tok = _synth_cred("ud_dev", "session_tok")

    monkeypatch.setenv("DEEPSEEK_API_KEY", ds_key)
    monkeypatch.setenv("GEMINI_API_KEY", gem_key)
    monkeypatch.setattr(sys_router, "load_user_settings", lambda: {})
    fake_effective = lambda k, d="": (  # noqa: E731
        "https://draw.239020.xyz"
        if k == "GEMINI_API_BASE_URL"
        else (ds_key if k == "DEEPSEEK_API_KEY" else d)
    )
    monkeypatch.setattr(sys_router, "get_effective_setting", fake_effective)
    monkeypatch.setattr(user_settings, "get_effective_setting", fake_effective)
    monkeypatch.setattr(sys_router, "get_configured_gemini_api_key", lambda: gem_key)
    monkeypatch.setattr(llm_engine, "get_configured_gemini_api_key", lambda: gem_key)

    # Matrix 1: resolve_llm_api_key_for_url strictly isolates relay hosts from direct keys
    # Preserve the desktop callback registered at import time, including on failure.
    monkeypatch.setattr(llm_engine, "_LLM_DEVICE_TOKEN_PROVIDER", None)
    try:
        for relay_url in (
            "https://draw.239020.xyz/v1/chat/completions",
            "https://draw.jiyan.ink/v1/chat/completions",
        ):
            assert llm_engine.resolve_llm_api_key_for_url(relay_url) == ""
        assert llm_engine.resolve_llm_api_key_for_url("https://api.deepseek.com/chat/completions") == ds_key

        llm_engine.register_urban_draw_llm_token_provider(lambda _u: ud_tok)
        assert llm_engine.resolve_llm_api_key_for_url("https://draw.239020.xyz/v1/chat/completions") == ud_tok
        assert llm_engine.resolve_llm_api_key_for_url("https://api.deepseek.com/chat/completions") == ds_key
    finally:
        llm_engine.register_urban_draw_llm_token_provider(None)

    # Matrix 2: test_llm_connectivity & test_image_connectivity fail closed on relay without ud_* credentials
    calls: list[dict[str, Any]] = []

    def _forbid_network(*args, **kwargs):
        calls.append({"args": args, "kwargs": kwargs})
        raise AssertionError("Unexpected outbound request when relay lacks UrbanDraw credentials")

    monkeypatch.setattr(requests, "get", _forbid_network)
    monkeypatch.setattr(requests, "post", _forbid_network)

    for relay_host in ("https://draw.239020.xyz", "https://draw.jiyan.ink"):
        r_llm = sys_router.test_llm_connectivity(
            {"base_url": f"{relay_host}/v1/chat/completions", "model": "deepseek-flash", "api_key": ""}
        )
        assert r_llm["ok"] is False and r_llm["status"] == "unconfigured"

        r_img_unauth = sys_router.test_image_connectivity(
            {"image_provider": "gemini", "gemini_base_url": relay_host}
        )
        assert r_img_unauth["ok"] is False and r_img_unauth["status"] == "unconfigured"

        r_img_bad_key = sys_router.test_image_connectivity(
            {"image_provider": "gemini", "gemini_base_url": relay_host, "gemini_api_key": gem_key}
        )
        assert r_img_bad_key["ok"] is False and "Google API Key" in r_img_bad_key["message"]

    assert calls == []

    # Matrix 3: resolve_agent_provider("auto", model=...) respects model family & excludes ollama_local
    assert "ollama_local" not in gateway.AGENT_PROVIDER_MODES

    monkeypatch.setattr(gateway, "_gemini_direct_is_configured", lambda: True)
    monkeypatch.setattr(gateway, "_relay_is_configured", lambda: False)
    monkeypatch.setattr(gateway, "_deepseek_is_configured", lambda: True)
    prov, _tpl, _lb = gateway.resolve_agent_provider("auto", model="deepseek-flash")
    assert prov == "deepseek"

    monkeypatch.setattr(gateway, "_deepseek_is_configured", lambda: True)
    monkeypatch.setattr(gateway, "_relay_is_configured", lambda: True)
    monkeypatch.setattr(
        gateway,
        "_configured_profile",
        lambda: (urlsplit("https://draw.239020.xyz/v1/chat/completions"), "deepseek-flash"),
    )
    prov_relay_pref, _tpl, _lb = gateway.resolve_agent_provider("auto", model="deepseek-flash")
    assert prov_relay_pref == "urbandraw_relay"

    monkeypatch.setattr(gateway, "_deepseek_is_configured", lambda: False)
    monkeypatch.setattr(gateway, "_relay_is_configured", lambda: True)
    monkeypatch.setattr(
        gateway,
        "_configured_profile",
        lambda: (urlsplit("https://api.deepseek.com/chat/completions"), "deepseek-chat"),
    )
    prov_relay, _tpl, _lb = gateway.resolve_agent_provider("auto", model="deepseek-flash")
    assert prov_relay == "urbandraw_relay"

    # With only DeepSeek configured, gemini-* MUST never be sent verbatim to api.deepseek.com
    monkeypatch.setattr(gateway, "_gemini_direct_is_configured", lambda: False)
    monkeypatch.setattr(gateway, "_relay_is_configured", lambda: False)
    monkeypatch.setattr(gateway, "_deepseek_is_configured", lambda: True)
    monkeypatch.setattr(gateway, "_deepseek_profile", lambda: ("api.deepseek.com", "deepseek-chat", ds_key))
    assert llm_engine._resolve_api_model("https://api.deepseek.com/chat/completions", "gemini-helium") == "deepseek-chat"

    sent_payloads: list[dict[str, Any]] = []

    class _FakeConn:
        def __init__(self, _host, _port, timeout=None):
            pass

        def request(self, _method, _path, body, _headers):
            sent_payloads.append(json.loads(body.decode("utf-8")))

        def getresponse(self):
            data = json.dumps(
                {
                    "model": sent_payloads[-1]["model"],
                    "choices": [{"message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 8, "completion_tokens": 4, "total_tokens": 12},
                }
            ).encode("utf-8")

            class _Resp:
                status = 200

                def read(self, _n: int = -1) -> bytes:
                    return data

                def getheader(self, _name: str, default=None):
                    return default

            return _Resp()

        def close(self):
            pass

    with patch("http.client.HTTPSConnection", _FakeConn):
        res = gateway.call_tool_chat_turn(
            messages=[{"role": "user", "content": "ping"}],
            provider_mode="auto",
            model="gemini-helium",
            opt_in=True,
            public_data=True,
        )
    assert res["provider"] == "deepseek"
    assert sent_payloads[-1]["model"] == "deepseek-chat"
