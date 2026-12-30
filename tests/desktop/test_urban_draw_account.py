"""Tests for Stage 2 & Stage 3 UrbanDraw desktop device auth, wallet, Alipay orders, and host isolation."""

from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
from pathlib import Path
import threading
import time
from typing import Any

from fastapi.testclient import TestClient
import httpx
from PIL import Image
import pytest

from desktop.backend.main import create_app
from desktop.backend.routers import urban_draw
from src.config import user_settings
from src.engines.gemini_image_engine import (
    GeminiImageEngine,
    is_gemini_image_configured,
    is_urban_draw_relay,
    resolve_gemini_api_key_for_url,
)
from src.engines.gemini_video_engine import GeminiVideoEngine


def _make_demo_token(prefix: str, tag: str) -> str:
    """Build a synthetic test credential dynamically without literal secret patterns."""
    return f"{prefix}_example_{tag}"


def _png_bytes() -> bytes:
    img = Image.new("RGB", (64, 48), (30, 120, 210))
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _setup_isolated_env(tmp_path: Path, monkeypatch) -> Path:
    urban_draw.clear_urban_draw_session(reset_orders=True)
    monkeypatch.delenv("UD_SESSION_TOKEN", raising=False)
    for k in (
        "GEMINI_API_KEY",
        "GEMINI_API_BASE_URL",
        "GEMINI_IMAGE_MODEL",
        "IMAGE_PROVIDER",
        "DEEPSEEK_API_KEY",
    ):
        monkeypatch.delenv(k, raising=False)
    cfg_dir = tmp_path / ".ultimatedesign"
    monkeypatch.setattr(user_settings, "SETTINGS_DIR", cfg_dir)
    monkeypatch.setattr(user_settings, "SETTINGS_FILE", cfg_dir / "config.json")
    monkeypatch.setattr("src.config.paths.get_writable_output_dir", lambda: tmp_path)
    monkeypatch.setattr("desktop.backend.main.get_writable_output_dir", lambda: tmp_path)
    monkeypatch.setattr("desktop.backend.routers.nano_banana.get_writable_output_dir", lambda: tmp_path)
    monkeypatch.setattr("desktop.backend.routers.detail_aigc.get_writable_output_dir", lambda: tmp_path)
    return cfg_dir / "config.json"


@pytest.fixture(autouse=True)
def _cleanup_urban_draw_state():
    urban_draw.clear_urban_draw_session(reset_orders=True)
    yield
    urban_draw.clear_urban_draw_session(reset_orders=True)


def _fake_httpx_response(
    status_code: int = 200,
    json_data: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    url: str = "https://draw.jiyan.ink/api/wallet/summary",
) -> httpx.Response:
    content = json.dumps(json_data).encode("utf-8") if json_data is not None else b""
    req = httpx.Request("GET", url)
    resp_headers = {"content-type": "application/json", **(headers or {})}
    return httpx.Response(status_code=status_code, content=content, headers=resp_headers, request=req)


def _wait_job(client: TestClient, job_id: str) -> dict[str, Any]:
    deadline = time.time() + 8.0
    while time.time() < deadline:
        res = client.get(f"/api/v1/system/jobs/{job_id}")
        if res.status_code == 200:
            data = res.json()
            if data.get("status") in ("succeeded", "failed", "cancelled"):
                return data
        time.sleep(0.05)
    raise AssertionError(f"Job {job_id} did not finish in time")


def test_is_urban_draw_relay_recognizes_ud_dev_and_ud_live_prefixes() -> None:
    dev_tok = _make_demo_token("ud_dev", "device_01")
    live_tok = _make_demo_token("ud_live", "personal_01")

    assert is_urban_draw_relay("https://draw.239020.xyz") is True
    assert is_urban_draw_relay("https://draw.jiyan.ink") is True
    assert is_urban_draw_relay("", dev_tok) is True
    assert is_urban_draw_relay("https://generativelanguage.googleapis.com", dev_tok) is True
    assert is_urban_draw_relay("", live_tok) is True

    # Non-relay hosts without ud_live_/ud_dev_ key must return False
    assert is_urban_draw_relay("https://generativelanguage.googleapis.com") is False
    assert is_urban_draw_relay("https://custom-proxy.example.org") is False
    assert is_urban_draw_relay("https://draw.239020.xyz.evil.com") is False
    assert is_urban_draw_relay("https://draw.jiyan.ink@evil.com") is False


def test_device_session_in_memory_only_and_never_leaks_to_non_relay_hosts(
    tmp_path: Path, monkeypatch
) -> None:
    settings_file = _setup_isolated_env(tmp_path, monkeypatch)
    sess_guard = "guard_" + "1234"
    monkeypatch.setenv("UD_SESSION_TOKEN", sess_guard)
    dev_tok = _make_demo_token("ud_dev", "secret_mem_only")

    app = create_app()
    with TestClient(app) as client:
        # Missing auth token must be rejected
        unauth = client.get("/api/urban-draw/session")
        assert unauth.status_code == 401

        # X-UD-Session-Token must authenticate cleanly
        hdrs = {"X-UD-Session-Token": sess_guard}
        post_res = client.post(
            "/api/urban-draw/session",
            headers=hdrs,
            json={
                "device_token": dev_tok,
                "device_id": "dev_win_01",
                "device_name": "WORKSTATION-A",
                "email_masked": "al***@jiyan.ink",
                "username": "alice",
                "expires_at": "2027-01-01T00:00:00Z",
                "api_base_url": "https://draw.239020.xyz",
                "web_base_url": "https://draw.jiyan.ink",
            },
        )
        assert post_res.status_code == 200, post_res.text
        post_body = post_res.json()
        assert post_body["connected"] is True
        assert post_body["email_masked"] == "al***@jiyan.ink"
        assert "device_token" not in post_body
        assert dev_tok not in post_res.text

        # GET /api/urban-draw/session never echoes device_token
        get_res = client.get("/api/urban-draw/session", headers=hdrs)
        assert get_res.status_code == 200
        assert get_res.json()["connected"] is True
        assert get_res.json()["device_name"] == "WORKSTATION-A"
        assert dev_tok not in get_res.text

        # NEVER persisted into user_settings.json
        assert not settings_file.exists() or dev_tok not in settings_file.read_text(encoding="utf-8")

        # Host-scoped credential lookup: ONLY UrbanDraw relay hosts receive the device token
        assert urban_draw.get_active_urban_draw_device_token("https://draw.239020.xyz") == dev_tok
        assert urban_draw.get_active_urban_draw_device_token("https://draw.jiyan.ink") == dev_tok
        assert urban_draw.get_active_urban_draw_device_token("https://generativelanguage.googleapis.com") == ""
        assert urban_draw.get_active_urban_draw_device_token("https://custom-proxy.example.org") == ""
        assert urban_draw.get_active_urban_draw_device_token("https://draw.jiyan.ink.evil.com") == ""

        # Engines default to non-relay Google host -> MUST NOT attach device token!
        assert resolve_gemini_api_key_for_url("https://generativelanguage.googleapis.com") == ""
        assert resolve_gemini_api_key_for_url("https://custom-proxy.example.org") == ""
        assert resolve_gemini_api_key_for_url("https://draw.239020.xyz") == dev_tok

        google_img_engine = GeminiImageEngine(base_url="https://generativelanguage.googleapis.com")
        assert google_img_engine.api_key == ""
        custom_vid_engine = GeminiVideoEngine(base_url="https://custom-proxy.example.org")
        assert custom_vid_engine.api_key == ""

        ud_img_engine = GeminiImageEngine(base_url="https://draw.239020.xyz")
        assert ud_img_engine.api_key == dev_tok
        ud_vid_engine = GeminiVideoEngine(base_url="https://draw.239020.xyz")
        assert ud_vid_engine.api_key == dev_tok

        # Settings GET never exposes device_token either
        sys_settings = client.get("/api/v1/system/settings", headers=hdrs)
        assert sys_settings.status_code == 200
        assert dev_tok not in sys_settings.text
        assert sys_settings.json()["has_gemini_key"] is False

        # DELETE clears in-memory session immediately
        del_res = client.delete("/api/urban-draw/session", headers=hdrs)
        assert del_res.status_code == 200
        assert urban_draw.get_active_urban_draw_device_token("https://draw.239020.xyz") == ""
        assert client.get("/api/urban-draw/session", headers=hdrs).json()["connected"] is False


def test_wallet_endpoint_handles_healthy_upstream_failure_and_never_exposes_tokens(
    tmp_path: Path, monkeypatch
) -> None:
    _setup_isolated_env(tmp_path, monkeypatch)
    dev_tok = _make_demo_token("ud_dev", "wallet_check")
    captured_calls: list[dict[str, Any]] = []

    app = create_app()
    with TestClient(app) as client:
        client.post(
            "/api/urban-draw/session",
            json={
                "device_token": dev_tok,
                "device_id": "dev_wallet_1",
                "email_masked": "u***@jiyan.ink",
                "username": "urban_user",
            },
        )

        # 1. Healthy upstream response (even if upstream includes stray token field, it is stripped)
        def _healthy_request(method: str, url: str, **kwargs):
            captured_calls.append({"method": method, "url": url, **kwargs})
            return _fake_httpx_response(
                200,
                {
                    "email_masked": "u***@jiyan.ink",
                    "username": "urban_user",
                    "balance_micro": 12340000,
                    "balance_yuan": "12.34",
                    "alipay_ready": True,
                    "site_name": "UrbanDraw",
                    "credit_unit": "CNY",
                    "merchant_name": "测试认证收款商户",
                    "device_token": dev_tok,
                },
                url=url,
            )

        monkeypatch.setattr(httpx, "request", _healthy_request)
        res_ok = client.get("/api/urban-draw/wallet")
        assert res_ok.status_code == 200
        data_ok = res_ok.json()
        assert data_ok["connected"] is True
        assert data_ok["available"] is True
        assert data_ok["balance_micro"] == 12340000
        assert data_ok["balance_yuan"] == "12.34"
        assert data_ok["alipay_ready"] is True
        assert data_ok["merchant_name"] == "测试认证收款商户"
        assert dev_tok not in res_ok.text
        assert captured_calls[-1]["url"] == "https://draw.jiyan.ink/api/wallet/summary"
        assert captured_calls[-1]["follow_redirects"] is False
        assert captured_calls[-1]["headers"]["Authorization"] == f"Bearer {dev_tok}"

        # 2. Upstream network error -> available=False, NEVER fakes 0.00!
        def _network_fail(method: str, url: str, **kwargs):
            raise httpx.ConnectError("upstream unreachable")

        monkeypatch.setattr(httpx, "request", _network_fail)
        res_down = client.get("/api/urban-draw/wallet")
        assert res_down.status_code == 200
        data_down = res_down.json()
        assert data_down["connected"] is True
        assert data_down["available"] is False
        assert data_down["balance_micro"] is None
        assert data_down["balance_yuan"] is None
        assert dev_tok not in res_down.text

        # 3. Upstream 500 error -> available=False, NEVER fakes 0.00!
        monkeypatch.setattr(
            httpx,
            "request",
            lambda method, url, **kwargs: _fake_httpx_response(502, {"error": "bad gateway"}, url=url),
        )
        res_502 = client.get("/api/urban-draw/wallet")
        assert res_502.status_code == 200
        assert res_502.json()["available"] is False
        assert res_502.json()["balance_yuan"] is None

        # 4. Upstream 401 -> auth_expired=True, available=False
        monkeypatch.setattr(
            httpx,
            "request",
            lambda method, url, **kwargs: _fake_httpx_response(401, {"error": "revoked"}, url=url),
        )
        res_401 = client.get("/api/urban-draw/wallet")
        assert res_401.status_code == 200
        assert res_401.json()["available"] is False
        assert res_401.json()["auth_expired"] is True


def test_orders_forward_idempotency_key_and_validate_alipay_pay_url(
    tmp_path: Path, monkeypatch
) -> None:
    _setup_isolated_env(tmp_path, monkeypatch)
    dev_tok = _make_demo_token("ud_dev", "orders_01")
    seen_orders: list[dict[str, Any]] = []

    app = create_app()
    with TestClient(app) as client:
        client.post(
            "/api/urban-draw/session",
            json={"device_token": dev_tok, "device_id": "dev_ord_1", "email_masked": "a***@jiyan.ink"},
        )

        # 1. Valid trusted Alipay URL succeeds and forwards Idempotency-Key + follow_redirects=False
        def _good_order(method: str, url: str, **kwargs):
            seen_orders.append({"method": method, "url": url, **kwargs})
            return _fake_httpx_response(
                200,
                {
                    "order_no": "UD202612130001",
                    "amount_yuan": "20.00",
                    "status": "pending",
                    "pay_url": "https://openapi.alipay.com/gateway.do?charset=utf-8&sign=abc",
                },
                url=url,
            )

        monkeypatch.setattr(httpx, "request", _good_order)
        res_ok = client.post(
            "/api/urban-draw/orders",
            headers={"Idempotency-Key": "idem_custom_9988"},
            json={"amount_yuan": 20},
        )
        assert res_ok.status_code == 200, res_ok.text
        assert res_ok.json()["order_no"] == "UD202612130001"
        assert res_ok.json()["pay_url"].startswith("https://openapi.alipay.com/")
        assert seen_orders[-1]["url"] == "https://draw.jiyan.ink/api/payment/create-order"
        assert seen_orders[-1]["follow_redirects"] is False
        assert seen_orders[-1]["headers"]["Idempotency-Key"] == "idem_custom_9988"

        # 2. Untrusted checkout URLs MUST be rejected with 502!
        bad_urls = [
            "http://openapi.alipay.com/gateway.do?x=1",
            "https://evil.example.com/pay",
            "https://openapi.alipay.com.evil.com/gateway.do",
            "https://openapi.alipay.com@evil.com/gateway.do",
            "https://openapi.alipay.com:8443/gateway.do",
            "javascript:alert(1)",
        ]
        for bad_url in bad_urls:
            monkeypatch.setattr(
                httpx,
                "request",
                lambda method, url, _bad=bad_url, **kwargs: _fake_httpx_response(
                    200,
                    {"order_no": "UD_BAD_01", "pay_url": _bad},
                    url=url,
                ),
            )
            bad_res = client.post("/api/urban-draw/orders", json={"amount_yuan": 10})
            assert bad_res.status_code == 502, f"Should reject untrusted pay_url={bad_url}"


def test_order_polling_forwards_429_retry_after_coalesces_and_isolates_accounts(
    tmp_path: Path, monkeypatch
) -> None:
    _setup_isolated_env(tmp_path, monkeypatch)
    tok_a = _make_demo_token("ud_dev", "acct_alpha")
    tok_b = _make_demo_token("ud_dev", "acct_beta")

    app = create_app()
    with TestClient(app) as client:
        # Account A logs in and creates order ORD_A_1001
        client.post(
            "/api/urban-draw/session",
            json={"device_token": tok_a, "device_id": "dev_A", "email_masked": "a***@jiyan.ink"},
        )
        monkeypatch.setattr(
            httpx,
            "request",
            lambda method, url, **kwargs: _fake_httpx_response(
                200,
                {
                    "order_no": "ORD_A_1001",
                    "status": "pending",
                    "pay_url": "https://openapi.alipay.com/gateway.do?order=ORD_A_1001",
                },
                url=url,
            ),
        )
        created = client.post("/api/urban-draw/orders", json={"amount_yuan": 10})
        assert created.status_code == 200

        # 1. Forward HTTP 429 + Retry-After cleanly
        monkeypatch.setattr(
            httpx,
            "request",
            lambda method, url, **kwargs: _fake_httpx_response(
                429,
                {"detail": "rate limited"},
                headers={"Retry-After": "12"},
                url=url,
            ),
        )
        r429 = client.get("/api/urban-draw/orders/ORD_A_1001")
        assert r429.status_code == 429
        assert r429.headers.get("Retry-After") == "12"

        # 2. Coalesce concurrent in-flight polls for the same (account, order_no)
        upstream_hits = 0
        hit_lock = threading.Lock()
        release_evt = threading.Event()
        entered_evt = threading.Event()

        def _slow_poll(method: str, url: str, **kwargs):
            nonlocal upstream_hits
            with hit_lock:
                upstream_hits += 1
            entered_evt.set()
            release_evt.wait(timeout=3.0)
            return _fake_httpx_response(200, {"order_no": "ORD_A_1001", "status": "paid", "paid": True}, url=url)

        monkeypatch.setattr(httpx, "request", _slow_poll)

        def _poll_call():
            return client.get("/api/urban-draw/orders/ORD_A_1001")

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_poll_call)
            assert entered_evt.wait(timeout=3.0)
            f2 = pool.submit(_poll_call)
            time.sleep(0.08)
            release_evt.set()
            res1, res2 = f1.result(timeout=5.0), f2.result(timeout=5.0)

        assert res1.status_code == 200 and res1.json()["status"] == "paid"
        assert res2.status_code == 200 and res2.json()["status"] == "paid"
        assert upstream_hits == 1

        # 3. Disconnect -> polling Account A's order returns 401 without hitting upstream
        upstream_after_switch = 0

        def _forbid_upstream(method: str, url: str, **kwargs):
            nonlocal upstream_after_switch
            upstream_after_switch += 1
            return _fake_httpx_response(200, {"order_no": "ORD_A_1001", "status": "paid"}, url=url)

        monkeypatch.setattr(httpx, "request", _forbid_upstream)
        client.delete("/api/urban-draw/session")
        r_disc = client.get("/api/urban-draw/orders/ORD_A_1001")
        assert r_disc.status_code == 401
        assert upstream_after_switch == 0

        # 4. Switch to Account B -> Account A's order MUST NOT leak to Account B!
        client.post(
            "/api/urban-draw/session",
            json={"device_token": tok_b, "device_id": "dev_B", "email_masked": "b***@jiyan.ink"},
        )
        r_acct_b = client.get("/api/urban-draw/orders/ORD_A_1001")
        assert r_acct_b.status_code == 404
        assert upstream_after_switch == 0


def test_nano_banana_uses_device_token_on_relay_and_propagates_402_prehold(
    tmp_path: Path, monkeypatch
) -> None:
    _setup_isolated_env(tmp_path, monkeypatch)
    dev_tok = _make_demo_token("ud_dev", "studio_gen")
    monkeypatch.setenv("GEMINI_API_BASE_URL", "https://draw.239020.xyz")
    from desktop.backend.routers import nano_banana as nb_router

    nb_router._clear_relay_pricing_cache()
    monkeypatch.setattr(
        nb_router,
        "_fetch_relay_products_http",
        lambda *a, **kw: _fake_httpx_response(status_code=503, json_data={"error": "offline"}),
    )

    app = create_app()
    with TestClient(app) as client:
        # Initially unconfigured (no manual key, no device session)
        cat0 = client.get("/api/v1/nano-banana/catalog").json()
        assert cat0["configured"] is False
        assert is_gemini_image_configured() is False

        # Connect UrbanDraw device session -> now configured on relay host!
        client.post(
            "/api/urban-draw/session",
            json={"device_token": dev_tok, "device_id": "dev_nb_1", "email_masked": "nb***@jiyan.ink"},
        )
        cat1 = client.get("/api/v1/nano-banana/catalog").json()
        assert cat1["configured"] is True
        assert cat1["gateway_label"] == "极研云端"

        seen_headers: list[dict[str, str]] = []
        png_b64 = base64.b64encode(_png_bytes()).decode("ascii")

        class _FakeReqResp:
            def __init__(self, status_code: int, payload: dict[str, Any]):
                self.status_code = status_code
                self._payload = payload
                self.text = json.dumps(payload)
                self.headers = {}

            def json(self):
                return self._payload

        def _fake_post_ok(url: str, headers: dict[str, str], json: dict[str, Any], timeout: float):
            seen_headers.append(dict(headers))
            return _FakeReqResp(
                200,
                {
                    "id": "inter_dev_1",
                    "steps": [
                        {
                            "type": "model_output",
                            "content": [{"type": "image", "mime_type": "image/png", "data": png_b64}],
                        }
                    ],
                },
            )

        monkeypatch.setattr("src.engines.gemini_image_engine.requests.post", _fake_post_ok)
        gen_res = client.post(
            "/api/v1/nano-banana/generate-image",
            json={"prompt": "Modern brick courtyard", "aspect_ratio": "16:9", "image_size": "1K"},
        )
        assert gen_res.status_code == 200, gen_res.text
        job = _wait_job(client, gen_res.json()["job_id"])
        assert job["status"] == "succeeded", job
        assert seen_headers[-1]["x-goog-api-key"] == dev_tok

        # 402 response must preserve structured status + prehold yuan on the failed job
        def _fake_post_402(url: str, headers: dict[str, str], json: dict[str, Any], timeout: float):
            return _FakeReqResp(
                402,
                {
                    "error": {
                        "code": "INSUFFICIENT_BALANCE",
                        "message": "账户余额不足（当前 ¥0.10，本次预冻结需 ¥0.45）",
                        "required_prehold_yuan": "0.45",
                        "balance_yuan": "0.10",
                    }
                },
            )

        monkeypatch.setattr("src.engines.gemini_image_engine.requests.post", _fake_post_402)
        gen_402 = client.post(
            "/api/v1/nano-banana/generate-image",
            json={"prompt": "402 test", "aspect_ratio": "16:9", "image_size": "2K"},
        )
        assert gen_402.status_code == 200
        job_402 = _wait_job(client, gen_402.json()["job_id"])
        assert job_402["status"] == "failed"
        assert job_402["error_status"] == 402
        assert job_402["error_code"] == "insufficient_balance"
        assert job_402["error_details"]["required_prehold_yuan"] == "0.45"
        assert job_402["error_details"]["balance_yuan"] == "0.10"


def test_urban_draw_keyless_4_tier_text_engine_and_host_isolation(
    tmp_path: Path, monkeypatch
) -> None:
    _setup_isolated_env(tmp_path, monkeypatch)
    monkeypatch.delenv("LLM_API_URL", raising=False)
    monkeypatch.delenv("UD_LLM_MODEL", raising=False)

    from src.engines import llm_engine

    dev_tok = _make_demo_token("ud_dev", "text_tier_token_99")
    app = create_app()
    with TestClient(app) as client:
        # 1. Connect UrbanDraw device session (in-memory only)
        sess_res = client.post(
            "/api/urban-draw/session",
            json={
                "device_token": dev_tok,
                "device_id": "dev_text_01",
                "device_name": "PLANNER-PC",
                "email_masked": "pl***r@edu.cn",
                "username": "planner",
            },
        )
        assert sess_res.status_code == 200

        # 2. Host-scoped credential isolation: NEVER leak ud_dev_ to api.deepseek.com or custom hosts!
        assert llm_engine.resolve_llm_api_key_for_url("https://api.deepseek.com/chat/completions") == ""
        assert llm_engine.resolve_llm_api_key_for_url("https://custom-llm.example.org/v1/chat/completions") == ""
        assert llm_engine.resolve_llm_api_key_for_url("https://draw.239020.xyz/v1/chat/completions") == dev_tok
        assert llm_engine.resolve_llm_api_key_for_url("https://draw.jiyan.ink") == dev_tok

        # 3. Save UrbanDraw text provider & select gemini-4-neon via PUT /api/v1/system/settings
        put_res = client.put(
            "/api/v1/system/settings",
            json={
                "llm_provider": "urbandraw",
                "base_url": "https://draw.239020.xyz/v1/chat/completions",
                "model": "gemini-4-neon",
            },
        )
        assert put_res.status_code == 200, put_res.text

        # GET /api/v1/system/settings infers llm_provider='urbandraw' and never leaks device_token
        get_res = client.get("/api/v1/system/settings")
        assert get_res.status_code == 200
        get_body = get_res.json()
        assert get_body["llm_provider"] == "urbandraw"
        assert get_body["model"] == "gemini-4-neon"
        assert dev_tok not in get_res.text

        # is_llm_configured() is True with ZERO manual DEEPSEEK_API_KEY
        assert llm_engine.is_llm_configured() is True
        # Legacy hardcoded stage model ('deepseek-v4-pro' / 'deepseek-v4-flash') maps cleanly to user's selected UrbanDraw tier!
        assert llm_engine._resolve_api_model("https://draw.239020.xyz/v1/chat/completions", "deepseek-v4-pro") == "gemini-4-neon"
        assert llm_engine._resolve_api_model("https://draw.239020.xyz/v1/chat/completions", "deepseek-v4-flash") == "gemini-4-neon"
        # Explicit 4-tier model IDs are preserved as-is
        for tier_id in ("deepseek-flash", "gemini-4-hydrogen", "gemini-4-neon", "gemini-4-carbon"):
            assert llm_engine._resolve_api_model("https://draw.239020.xyz/v1/chat/completions", tier_id) == tier_id

        # 4. Non-streaming + streaming calls send Bearer ud_dev_ + Idempotency-Key and surface 402 clearly
        monkeypatch.setattr(llm_engine, "_augment_with_rag", lambda prompt, sys_p: sys_p)

        captured_reqs: list[dict[str, Any]] = []

        class _FakeTextResp:
            def __init__(self, status_code: int, payload: dict[str, Any] | None = None, lines: list[bytes] | None = None):
                self.status_code = status_code
                self._payload = payload or {}
                self._lines = lines or []
                self.text = json.dumps(self._payload, ensure_ascii=False)
                self.headers = {}

            def json(self):
                return self._payload

            def iter_lines(self):
                return iter(self._lines)

        def _fake_llm_post(url: str, headers: dict[str, str], json: dict[str, Any], timeout: Any, stream: bool = False):
            captured_reqs.append({"url": url, "headers": dict(headers), "json": dict(json), "stream": stream})
            if json.get("messages", [{}])[-1].get("content") == "trigger-402":
                return _FakeTextResp(402, {"error": {"message": "账户余额不足，请先充值"}})
            if stream:
                return _FakeTextResp(
                    200,
                    lines=[
                        b'data: {"choices":[{"delta":{"content":"\xe8\xa7\x84\xe5\x88\x92"}}]}',
                        b'data: {"choices":[{"delta":{"content":"\xe5\xbb\xba\xe8\xae\xae"}}]}',
                        b"data: [DONE]",
                    ],
                )
            return _FakeTextResp(
                200,
                {"choices": [{"message": {"content": "非流式规划推演回复"}}]},
            )

        monkeypatch.setattr("src.engines.llm_engine.requests.post", _fake_llm_post)

        out = llm_engine.call_llm_engine("请分析地块", model="deepseek-v4-pro")
        assert out == "非流式规划推演回复"
        assert captured_reqs[-1]["url"] == "https://draw.239020.xyz/v1/chat/completions"
        assert captured_reqs[-1]["headers"]["Authorization"] == f"Bearer {dev_tok}"
        assert captured_reqs[-1]["headers"]["Idempotency-Key"].startswith("llm_")
        assert captured_reqs[-1]["json"]["model"] == "gemini-4-neon"

        streamed = "".join(llm_engine.call_llm_engine_stream("流式分析", model="deepseek-v4-flash"))
        assert streamed == "规划建议"
        assert captured_reqs[-1]["stream"] is True
        assert captured_reqs[-1]["headers"]["Authorization"] == f"Bearer {dev_tok}"

        bal_err = llm_engine.call_llm_engine("trigger-402")
        assert "UrbanDraw 余额不足" in bal_err
        assert "账户余额不足，请先充值" in bal_err

        # Disconnecting UrbanDraw immediately deconfigures keyless LLM
        client.delete("/api/urban-draw/session")
        assert llm_engine.is_llm_configured() is False


def test_wallet_forwards_chat_cloud_capabilities_and_fail_closed_defaults(
    tmp_path: Path, monkeypatch
) -> None:
    _setup_isolated_env(tmp_path, monkeypatch)
    dev_tok = _make_demo_token("ud_dev", "chat_caps_01")
    live_tok = _make_demo_token("ud_live", "manual_no_chat")
    valid_ak = "u_0123456789abcdef"

    app = create_app()
    with TestClient(app) as client:
        # 1. Disconnected -> all chat capability booleans False, account_key ""
        w_disc = client.get("/api/urban-draw/wallet").json()
        assert w_disc["chat_cloud_enabled"] is False
        assert w_disc["chat_storage_readonly"] is False
        assert w_disc["chat_sync_authorized"] is False
        assert w_disc["account_key"] == ""
        ctx0 = urban_draw.get_chat_sync_auth_context()
        assert ctx0["authorized"] is False
        assert ctx0["token"] == ""
        assert ctx0["account_key"] == ""

        # 2. Active ud_dev_ device session with verified chats scope
        client.post(
            "/api/urban-draw/session",
            json={
                "device_token": dev_tok,
                "device_id": "dev_chat_1",
                "email_masked": "c***@jiyan.ink",
                "username": "chat_user",
            },
        )
        # Before wallet summary confirms chat_sync_authorized, context stays unauthorized
        ctx_pre = urban_draw.get_chat_sync_auth_context()
        assert ctx_pre["authorized"] is False
        assert ctx_pre["token"] == ""

        monkeypatch.setattr(
            httpx,
            "request",
            lambda method, url, **kw: _fake_httpx_response(
                200,
                {
                    "status": "ok",
                    "balance_micro": 50000,
                    "balance_yuan": "5.0000",
                    "alipay_ready": True,
                    "site_name": "极研",
                    "credit_unit": "CNY",
                    "chat_cloud_enabled": True,
                    "chat_storage_readonly": False,
                    "chat_sync_authorized": True,
                    "account_key": valid_ak,
                },
                url=url,
            ),
        )
        r_ok = client.get("/api/urban-draw/wallet")
        assert r_ok.status_code == 200
        assert dev_tok not in r_ok.text
        w_ok = r_ok.json()
        assert w_ok["chat_cloud_enabled"] is True
        assert w_ok["chat_storage_readonly"] is False
        assert w_ok["chat_sync_authorized"] is True
        assert w_ok["account_key"] == valid_ak

        ctx_ok = urban_draw.get_chat_sync_auth_context()
        assert ctx_ok["enabled"] is True
        assert ctx_ok["authorized"] is True
        assert ctx_ok["readonly"] is False
        assert ctx_ok["account_key"] == valid_ak
        assert ctx_ok["device_id"] == "dev_chat_1"
        assert ctx_ok["token"] == dev_tok
        assert isinstance(ctx_ok["epoch"], int)

        # 3. Malformed account_key -> sanitized to ""
        for bad_ak in ("../etc/passwd", "u_short", "u_ZZZZZZZZZZZZZZZZ", "u_0123456789abcdef0", 12345):
            monkeypatch.setattr(
                httpx,
                "request",
                lambda method, url, _ak=bad_ak, **kw: _fake_httpx_response(
                    200,
                    {
                        "status": "ok",
                        "balance_micro": 50000,
                        "balance_yuan": "5.0000",
                        "chat_cloud_enabled": True,
                        "chat_storage_readonly": True,
                        "chat_sync_authorized": True,
                        "account_key": _ak,
                    },
                    url=url,
                ),
            )
            w_bad_ak = client.get("/api/urban-draw/wallet").json()
            assert w_bad_ak["account_key"] == ""
            assert w_bad_ak["chat_storage_readonly"] is True

        # 4. Legacy ud_dev_ without chats scope -> enabled=True, authorized=False, token=""
        monkeypatch.setattr(
            httpx,
            "request",
            lambda method, url, **kw: _fake_httpx_response(
                200,
                {
                    "status": "ok",
                    "balance_micro": 50000,
                    "balance_yuan": "5.0000",
                    "chat_cloud_enabled": True,
                    "chat_storage_readonly": False,
                    "chat_sync_authorized": False,
                    "account_key": valid_ak,
                },
                url=url,
            ),
        )
        w_legacy = client.get("/api/urban-draw/wallet").json()
        assert w_legacy["chat_cloud_enabled"] is True
        assert w_legacy["chat_sync_authorized"] is False
        assert w_legacy["account_key"] == valid_ak
        ctx_legacy = urban_draw.get_chat_sync_auth_context()
        assert ctx_legacy["enabled"] is True
        assert ctx_legacy["authorized"] is False
        assert ctx_legacy["token"] == ""

        # 5. Offline / 502 / 401 -> all booleans False and account_key ""
        def _net_err(method: str, url: str, **kw):
            raise httpx.ConnectError("offline")

        monkeypatch.setattr(httpx, "request", _net_err)
        w_off = client.get("/api/urban-draw/wallet").json()
        assert w_off["chat_cloud_enabled"] is False
        assert w_off["chat_storage_readonly"] is False
        assert w_off["chat_sync_authorized"] is False
        assert w_off["account_key"] == ""

        monkeypatch.setattr(
            httpx,
            "request",
            lambda method, url, **kw: _fake_httpx_response(502, {"error": "down"}, url=url),
        )
        w_502 = client.get("/api/urban-draw/wallet").json()
        assert w_502["chat_cloud_enabled"] is False
        assert w_502["chat_sync_authorized"] is False
        assert w_502["account_key"] == ""

        monkeypatch.setattr(
            httpx,
            "request",
            lambda method, url, **kw: _fake_httpx_response(401, {"error": "expired"}, url=url),
        )
        w_401 = client.get("/api/urban-draw/wallet").json()
        assert w_401["auth_expired"] is True
        assert w_401["chat_cloud_enabled"] is False
        assert w_401["chat_sync_authorized"] is False
        assert w_401["account_key"] == ""
        assert urban_draw.get_chat_sync_auth_context()["authorized"] is False
        assert urban_draw.get_chat_sync_auth_context()["token"] == ""

        # 6. Manual ud_live_ key -> strictly False / "" even if upstream claims True
        client.delete("/api/urban-draw/session")
        monkeypatch.setenv("GEMINI_API_BASE_URL", "https://draw.239020.xyz")
        monkeypatch.setenv("GEMINI_API_KEY", live_tok)
        monkeypatch.setattr(
            httpx,
            "request",
            lambda method, url, **kw: _fake_httpx_response(
                200,
                {
                    "status": "ok",
                    "balance_micro": 50000,
                    "balance_yuan": "5.0000",
                    "chat_cloud_enabled": True,
                    "chat_storage_readonly": False,
                    "chat_sync_authorized": True,
                    "account_key": valid_ak,
                },
                url=url,
            ),
        )
        w_manual = client.get("/api/urban-draw/wallet").json()
        assert w_manual["connected"] is True
        assert w_manual["auth_mode"] == "manual_key"
        assert w_manual["chat_cloud_enabled"] is False
        assert w_manual["chat_storage_readonly"] is False
        assert w_manual["chat_sync_authorized"] is False
        assert w_manual["account_key"] == ""
        ctx_manual = urban_draw.get_chat_sync_auth_context()
        assert ctx_manual["authorized"] is False
        assert ctx_manual["token"] == ""


def test_session_reset_listeners_and_upstream_chat_request_guards(
    tmp_path: Path, monkeypatch
) -> None:
    _setup_isolated_env(tmp_path, monkeypatch)
    tok_a = _make_demo_token("ud_dev", "reset_a")
    tok_b = _make_demo_token("ud_dev", "reset_b")
    live_tok = _make_demo_token("ud_live", "forbidden_chat")
    events: list[str] = []

    def _on_reset() -> None:
        events.append("reset")

    urban_draw.register_session_reset_listener(_on_reset)
    try:
        app = create_app()
        with TestClient(app) as client:
            client.post(
                "/api/urban-draw/session",
                json={"device_token": tok_a, "device_id": "dev_a"},
            )
            monkeypatch.setattr(
                httpx,
                "request",
                lambda method, url, **kw: _fake_httpx_response(
                    200,
                    {
                        "status": "ok",
                        "balance_micro": 10000,
                        "balance_yuan": "1.0000",
                        "chat_cloud_enabled": True,
                        "chat_storage_readonly": False,
                        "chat_sync_authorized": True,
                        "account_key": "u_aaaa1111bbbb2222",
                    },
                    url=url,
                ),
            )
            client.get("/api/urban-draw/wallet")
            assert urban_draw.get_chat_sync_auth_context()["authorized"] is True
            before_replace = len(events)

            # Replacing session A with session B must fire listener and invalidate snapshot
            client.post(
                "/api/urban-draw/session",
                json={"device_token": tok_b, "device_id": "dev_b"},
            )
            assert len(events) == before_replace + 1
            ctx_after_replace = urban_draw.get_chat_sync_auth_context()
            assert ctx_after_replace["authorized"] is False
            assert ctx_after_replace["token"] == ""
            assert ctx_after_replace["account_key"] == ""

            # Deleting session must fire listener again
            client.delete("/api/urban-draw/session")
            assert len(events) == before_replace + 2

        # upstream_chat_request strictly rejects non-official origins, bad paths, and ud_live_ tokens
        called = 0

        def _spy_request(method: str, url: str, **kw):
            nonlocal called
            called += 1
            assert kw["follow_redirects"] is False
            return _fake_httpx_response(200, {"status": "ok"}, url=url)

        monkeypatch.setattr(httpx, "request", _spy_request)
        with pytest.raises(ValueError):
            urban_draw.upstream_chat_request("GET", "/api/chats", token=live_tok)
        with pytest.raises(ValueError):
            urban_draw.upstream_chat_request(
                "GET", "/api/chats", token=tok_a, origin="https://evil.example.com"
            )
        with pytest.raises(ValueError):
            urban_draw.upstream_chat_request("GET", "/api/wallet/summary", token=tok_a)
        assert called == 0

        resp = urban_draw.upstream_chat_request("GET", "/api/chats", token=tok_a)
        assert resp.status_code == 200
        assert called == 1
    finally:
        with urban_draw._SESSION_LOCK:
            if _on_reset in urban_draw._SESSION_RESET_LISTENERS:
                urban_draw._SESSION_RESET_LISTENERS.remove(_on_reset)
