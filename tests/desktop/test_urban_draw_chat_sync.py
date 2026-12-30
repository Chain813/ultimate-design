"""Tests for UltimateDESIGN Desktop cloud chat sync engine, Copilot persistence, and Studio sync."""

from __future__ import annotations

from io import BytesIO
import json
import os
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
import httpx
from PIL import Image
import pytest

from desktop.backend.main import create_app
from desktop.backend.routers import urban_draw
from src.config import user_settings


def _make_demo_token(prefix: str, tag: str) -> str:
    return f"{prefix}_sync_test_{tag}"


def _make_png(path: Path, size: tuple[int, int] = (2400, 1600), mode: str = "RGB") -> Path:
    """Create a realistic high-entropy test PNG on disk."""
    w, h = size
    # Draw stripes + gradient so Pillow compression exercises real image codecs
    raw = bytearray(w * h * (4 if mode == "RGBA" else 3))
    stride = 4 if mode == "RGBA" else 3
    for y in range(h):
        row_off = y * w * stride
        for x in range(w):
            off = row_off + x * stride
            raw[off] = (x * 7 + y * 3) & 0xFF
            raw[off + 1] = (x * 3 + y * 11) & 0xFF
            raw[off + 2] = (x ^ y) & 0xFF
            if stride == 4:
                raw[off + 3] = 220
    img = Image.frombytes(mode, (w, h), bytes(raw))
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, format="PNG")
    return path


def _make_noisy_png(path: Path, size: tuple[int, int] = (1800, 1800)) -> Path:
    """Create a worst-case incompressible noisy PNG to verify WebP <= 512 KB cap."""
    w, h = size
    img = Image.frombytes("RGB", (w, h), os.urandom(w * h * 3))
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, format="PNG")
    return path


def _webp_bytes(size: tuple[int, int] = (64, 48)) -> bytes:
    img = Image.new("RGB", size, (40, 110, 190))
    buf = BytesIO()
    img.save(buf, format="WEBP", quality=80)
    return buf.getvalue()


def _fake_httpx_response(
    status_code: int = 200,
    json_data: dict[str, Any] | None = None,
    content: bytes | None = None,
    headers: dict[str, str] | None = None,
    url: str = "https://draw.jiyan.ink/api/chats",
) -> httpx.Response:
    if content is not None:
        raw = content
        default_ct = "application/octet-stream"
    elif json_data is not None:
        raw = json.dumps(json_data).encode("utf-8")
        default_ct = "application/json"
    else:
        raw = b""
        default_ct = "application/json"
    resp_headers = {"content-type": default_ct, **(headers or {})}
    return httpx.Response(
        status_code=status_code,
        content=raw,
        headers=resp_headers,
        request=httpx.Request("GET", url),
    )


def _setup_isolated_env(tmp_path: Path, monkeypatch) -> None:
    urban_draw.clear_urban_draw_session(reset_orders=True)
    monkeypatch.delenv("UD_SESSION_TOKEN", raising=False)
    for k in (
        "GEMINI_API_KEY",
        "GEMINI_API_BASE_URL",
        "GEMINI_IMAGE_MODEL",
        "IMAGE_PROVIDER",
        "DEEPSEEK_API_KEY",
        "LLM_API_URL",
    ):
        monkeypatch.delenv(k, raising=False)
    cfg_dir = tmp_path / ".ultimatedesign"
    monkeypatch.setattr(user_settings, "SETTINGS_DIR", cfg_dir)
    monkeypatch.setattr(user_settings, "SETTINGS_FILE", cfg_dir / "config.json")
    monkeypatch.setattr("src.config.paths.get_writable_output_dir", lambda: tmp_path)
    monkeypatch.setattr("desktop.backend.main.get_writable_output_dir", lambda: tmp_path)
    monkeypatch.setattr("desktop.backend.routers.nano_banana.get_writable_output_dir", lambda: tmp_path)
    monkeypatch.setattr("desktop.backend.routers.detail_aigc.get_writable_output_dir", lambda: tmp_path)
    monkeypatch.setattr("src.core.runtime_adapter._PROJECT_STATES", {})
    monkeypatch.setattr("src.core.runtime_adapter._ACTIVE_PROJECT_ID", "proj_alpha")


def _connect_device_and_authorize(
    client: TestClient,
    monkeypatch,
    *,
    dev_token: str,
    device_id: str = "dev_win_01",
    account_key: str = "u_0123456789abcdef",
    chat_cloud_enabled: bool = True,
    chat_sync_authorized: bool = True,
    chat_storage_readonly: bool = False,
) -> None:
    res = client.post(
        "/api/urban-draw/session",
        json={
            "device_token": dev_token,
            "device_id": device_id,
            "email_masked": "s***@jiyan.ink",
            "username": "student",
        },
    )
    assert res.status_code == 200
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
                "chat_cloud_enabled": chat_cloud_enabled,
                "chat_storage_readonly": chat_storage_readonly,
                "chat_sync_authorized": chat_sync_authorized,
                "account_key": account_key,
            },
            url=url,
        ),
    )
    w = client.get("/api/urban-draw/wallet")
    assert w.status_code == 200


@pytest.fixture(autouse=True)
def _reset_state():
    urban_draw.clear_urban_draw_session(reset_orders=True)
    yield
    urban_draw.clear_urban_draw_session(reset_orders=True)


def test_encode_webp_preview_resizes_and_enforces_512kb_cap(tmp_path: Path) -> None:
    from desktop.backend.routers.urban_draw_chat_sync import (
        MAX_PREVIEW_BYTES,
        encode_webp_preview,
    )

    large_png = _make_png(tmp_path / "large.png", size=(2400, 1600), mode="RGB")
    webp_data, w, h, sha = encode_webp_preview(large_png)
    assert webp_data[:4] == b"RIFF" and webp_data[8:12] == b"WEBP"
    assert max(w, h) <= 1280
    assert w == 1280 and h == 853
    assert 0 < len(webp_data) <= MAX_PREVIEW_BYTES
    assert len(sha) == 64

    # Worst-case incompressible noise must still converge <= 512 KB
    noisy_png = _make_noisy_png(tmp_path / "noisy.png", size=(1600, 1600))
    noisy_webp, nw, nh, nsha = encode_webp_preview(noisy_png)
    assert noisy_webp[:4] == b"RIFF" and noisy_webp[8:12] == b"WEBP"
    assert len(noisy_webp) <= MAX_PREVIEW_BYTES
    assert nw > 0 and nh > 0 and len(nsha) == 64


def test_sanitize_studio_and_copilot_strip_all_local_os_paths_and_inline_base64() -> None:
    from desktop.backend.routers.urban_draw_chat_sync import (
        sanitize_copilot_session_for_cloud,
        sanitize_studio_session_for_cloud,
    )

    session = {
        "id": "nb_abc1234567",
        "title": r"C:\Users\alice\Desktop\方案一",
        "style_anchor": {
            "turn_id": "nb_turn_1",
            "image_path": r"E:\AI-based-project\urban-platform\output\nano_banana\outputs\nb_turn_1.png",
            "image_url": "/output/nano_banana/outputs/nb_turn_1.png",
            "label": r"/Users/alice/anchor.png 砖石立面",
        },
        "turns": [
            {
                "id": "nb_turn_1",
                "kind": "image",
                "mode": "generate",
                "project_id": "proj_alpha",
                "model": "gemini-nano-banana-3",
                "model_label": "Nano Banana 3",
                "prompt": r"参考 E:\secret\plan.png 与 /home/student/site.png，生成街景 data:image/png;base64,AAAA",
                "image_size": "2K",
                "aspect_ratio": "16:9",
                "strict_gis_anchor": True,
                "image_path": r"E:\AI-based-project\urban-platform\output\nano_banana\outputs\nb_turn_1.png",
                "source_before_path": r"C:\Users\alice\before.png",
                "layer_paths": [r"C:\tmp\l0.png", r"C:\tmp\l1.png"],
                "svg_path": r"C:\tmp\vec.svg",
                "video_path": r"C:\tmp\vid.mp4",
                "local_path": r"/Users/alice/local.bin",
                "charged_yuan": "0.4500",
                "created_at": "2026-12-30T08:00:00Z",
            }
        ],
    }
    att_map = {
        "nb_turn_1": [
            {
                "id": "att_" + "a" * 24,
                "kind": "generated_image",
                "file_name": r"C:\Users\alice\render.webp",
                "width": 1280,
                "height": 720,
            }
        ],
        "__style_anchor__": "att_" + "b" * 24,
    }
    payload = sanitize_studio_session_for_cloud(session, att_map, "dev_pc_1")
    dumped = json.dumps(payload, ensure_ascii=False)

    assert payload["schema_version"] == 1
    assert payload["channel"] == "desktop_studio"
    assert payload["project_id"] == "proj_alpha"
    assert payload["session_meta"]["style_anchor"]["attachment_id"] == "att_" + "b" * 24
    assert len(payload["messages"]) == 1
    msg = payload["messages"][0]
    assert msg["role"] == "studio_turn"
    assert msg["studio_meta"]["layer_count"] == 2
    assert msg["studio_meta"]["has_svg"] is True
    assert msg["attachments"][0]["file_name"] == "render.webp"

    for forbidden in (
        "image_path",
        "video_path",
        "source_before_path",
        "layer_paths",
        "svg_path",
        "local_path",
        "C:\\",
        "E:\\",
        "/Users/",
        "/home/",
        "data:image/",
    ):
        assert forbidden not in dumped, f"Leaked forbidden token {forbidden!r} in {dumped}"

    cop_payload = sanitize_copilot_session_for_cloud(
        "proj_alpha",
        [
            {
                "id": "m_1",
                "role": "user",
                "content": r"请核查 C:\Users\bob\控规.pdf",
                "created_at": "2026-12-30T08:01:00Z",
            },
            {
                "id": "m_2",
                "role": "assistant",
                "content": "限高不超过 24 米。",
                "created_at": "2026-12-30T08:01:05Z",
                "citations": [{"source": "《控规通则》", "content": "限高 24m", "score": 0.92}],
            },
        ],
    )
    cop_dump = json.dumps(cop_payload, ensure_ascii=False)
    assert cop_payload["schema_version"] == 1
    assert cop_payload["channel"] == "desktop_copilot"
    assert cop_payload["project_id"] == "proj_alpha"
    assert [m["role"] for m in cop_payload["messages"]] == ["user", "model"]
    assert "C:\\" not in cop_dump


def test_merge_messages_by_id_is_lossless_and_deterministic() -> None:
    from desktop.backend.routers.urban_draw_chat_sync import merge_messages_by_id

    local_msgs = [
        {"id": "t_1", "role": "studio_turn", "created_at": "2026-12-30T08:00:00Z", "text": "A", "studio_meta": {"status": "pending"}, "attachments": []},
        {"id": "t_local_only", "role": "studio_turn", "created_at": "2026-12-30T08:05:00Z", "text": "Local", "studio_meta": {"status": "succeeded"}, "attachments": []},
    ]
    cloud_msgs = [
        {"id": "t_1", "role": "studio_turn", "created_at": "2026-12-30T08:00:00Z", "text": "A", "studio_meta": {"status": "succeeded"}, "attachments": [{"id": "att_" + "1" * 24}]},
        {"id": "t_cloud_only", "role": "studio_turn", "created_at": "2026-12-30T08:02:00Z", "text": "Cloud", "studio_meta": {"status": "succeeded"}, "attachments": []},
    ]
    merged = merge_messages_by_id(local_msgs, cloud_msgs)
    assert [m["id"] for m in merged] == ["t_1", "t_cloud_only", "t_local_only"]
    assert merged[0]["studio_meta"]["status"] == "succeeded"
    assert len(merged[0]["attachments"]) == 1


def test_push_thread_retries_once_on_409_version_conflict_with_union_merge(
    tmp_path: Path, monkeypatch
) -> None:
    from desktop.backend.routers.urban_draw_chat_sync import (
        ChatSyncCoordinator,
        sanitize_copilot_session_for_cloud,
    )

    _setup_isolated_env(tmp_path, monkeypatch)
    dev_tok = _make_demo_token("ud_dev", "conflict_409")
    app = create_app()
    with TestClient(app) as client:
        _connect_device_and_authorize(client, monkeypatch, dev_token=dev_tok)

        calls: list[tuple[str, str, Any]] = []
        put_attempts = 0

        def _fake_upstream(method: str, url: str, **kw):
            nonlocal put_attempts
            calls.append((method, url, kw.get("json")))
            if method == "PUT":
                put_attempts += 1
                if put_attempts == 1:
                    return _fake_httpx_response(
                        409,
                        {"code": "VERSION_CONFLICT", "current_version": 4},
                        url=url,
                    )
                return _fake_httpx_response(200, {"status": "ok", "version": 5}, url=url)
            if method == "GET":
                return _fake_httpx_response(
                    200,
                    {
                        "id": "th_cop_test12345678",
                        "version": 4,
                        "messages": [
                            {"id": "m_pc2", "role": "user", "created_at": "2026-12-30T08:02:00Z", "text": "From PC 2"},
                        ],
                    },
                    url=url,
                )
            raise AssertionError(f"Unexpected call {method} {url}")

        monkeypatch.setattr(httpx, "request", _fake_upstream)

        coord = ChatSyncCoordinator()
        payload = sanitize_copilot_session_for_cloud(
            "proj_alpha",
            [{"id": "m_pc1", "role": "user", "content": "From PC 1", "created_at": "2026-12-30T08:05:00Z"}],
        )
        res = coord.push_thread_with_conflict_retry(
            "desktop_copilot",
            "th_cop_test12345678",
            payload,
            expected_version=3,
        )
        assert res is not None
        assert res["version"] == 5
        assert put_attempts == 2
        second_put_body = [body for m, _, body in calls if m == "PUT"][1]
        assert second_put_body["expected_version"] == 4
        assert [m["id"] for m in second_put_body["messages"]] == ["m_pc2", "m_pc1"]


def test_zero_egress_for_ud_live_legacy_device_readonly_and_non_official_origin(
    tmp_path: Path, monkeypatch
) -> None:
    from desktop.backend.routers.urban_draw_chat_sync import (
        ChatSyncCoordinator,
        sanitize_copilot_session_for_cloud,
    )

    _setup_isolated_env(tmp_path, monkeypatch)
    app = create_app()
    upstream_hits = 0

    def _spy(method: str, url: str, **kw):
        nonlocal upstream_hits
        upstream_hits += 1
        return _fake_httpx_response(200, {"status": "ok"}, url=url)

    coord = ChatSyncCoordinator()
    payload = sanitize_copilot_session_for_cloud(
        "proj_alpha",
        [{"id": "m_1", "role": "user", "content": "hello", "created_at": "2026-12-30T08:00:00Z"}],
    )

    with TestClient(app) as client:
        # 1. Manual ud_live_ key -> ZERO upstream chat calls
        monkeypatch.setenv("GEMINI_API_BASE_URL", "https://draw.239020.xyz")
        monkeypatch.setenv("GEMINI_API_KEY", _make_demo_token("ud_live", "no_sync"))
        monkeypatch.setattr(httpx, "request", _spy)
        assert coord.push_thread_with_conflict_retry("desktop_copilot", "th_cop_111122223333", payload) is None
        assert coord.pull_channel_threads("desktop_copilot", "proj_alpha") == []
        assert upstream_hits == 0

        # 2. Legacy ud_dev_ without chats scope -> ZERO upstream chat calls
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        _connect_device_and_authorize(
            client,
            monkeypatch,
            dev_token=_make_demo_token("ud_dev", "legacy_no_chats"),
            chat_cloud_enabled=True,
            chat_sync_authorized=False,
        )
        monkeypatch.setattr(httpx, "request", _spy)
        assert coord.push_thread_with_conflict_retry("desktop_copilot", "th_cop_111122223333", payload) is None
        assert coord.pull_channel_threads("desktop_copilot", "proj_alpha") == []
        assert upstream_hits == 0

        # 3. Readonly mode -> ZERO write calls
        _connect_device_and_authorize(
            client,
            monkeypatch,
            dev_token=_make_demo_token("ud_dev", "readonly_dev"),
            chat_cloud_enabled=True,
            chat_sync_authorized=True,
            chat_storage_readonly=True,
        )
        monkeypatch.setattr(httpx, "request", _spy)
        assert coord.push_thread_with_conflict_retry("desktop_copilot", "th_cop_111122223333", payload) is None
        assert upstream_hits == 0

        # 4. Tampered non-official origin -> ZERO upstream chat calls
        with urban_draw._SESSION_LOCK:
            assert urban_draw._DEVICE_SESSION is not None
            urban_draw._DEVICE_SESSION["web_base_url"] = "https://evil.example.com"
        assert coord.push_thread_with_conflict_retry("desktop_copilot", "th_cop_111122223333", payload) is None
        assert upstream_hits == 0


def test_attachment_proxy_and_status_routes_validate_auth_id_mime_and_size(
    tmp_path: Path, monkeypatch
) -> None:
    _setup_isolated_env(tmp_path, monkeypatch)
    dev_tok = _make_demo_token("ud_dev", "proxy_att_01")
    valid_att = "att_" + "a1b2c3d4" * 3
    valid_webp = _webp_bytes()

    app = create_app()
    with TestClient(app) as client:
        # Disconnected -> 404 on valid att_id, 400 on malformed att_id
        assert client.get(f"/api/urban-draw/chat-sync/attachments/{valid_att}").status_code == 404
        assert client.get("/api/urban-draw/chat-sync/attachments/bad_id").status_code == 400

        st0 = client.get("/api/urban-draw/chat-sync/status").json()
        assert st0["authorized"] is False
        assert "token" not in st0

        _connect_device_and_authorize(client, monkeypatch, dev_token=dev_tok)

        seen: list[dict[str, Any]] = []

        def _good_att(method: str, url: str, **kw):
            seen.append({"method": method, "url": url, **kw})
            return _fake_httpx_response(
                200,
                content=valid_webp,
                headers={"content-type": "image/webp"},
                url=url,
            )

        monkeypatch.setattr(httpx, "request", _good_att)
        r_ok = client.get(f"/api/urban-draw/chat-sync/attachments/{valid_att}")
        assert r_ok.status_code == 200
        assert r_ok.content == valid_webp
        assert r_ok.headers["content-type"].startswith("image/webp")
        assert r_ok.headers["x-content-type-options"] == "nosniff"
        assert "private" in r_ok.headers["cache-control"]
        assert seen[-1]["follow_redirects"] is False
        assert seen[-1]["headers"]["Authorization"] == f"Bearer {dev_tok}"

        # Reject non-image MIME (SVG / HTML)
        monkeypatch.setattr(
            httpx,
            "request",
            lambda method, url, **kw: _fake_httpx_response(
                200,
                content=b"<svg><script>alert(1)</script></svg>",
                headers={"content-type": "image/svg+xml"},
                url=url,
            ),
        )
        assert client.get(f"/api/urban-draw/chat-sync/attachments/{valid_att}").status_code == 502

        # Reject oversized > 1 MB body
        monkeypatch.setattr(
            httpx,
            "request",
            lambda method, url, **kw: _fake_httpx_response(
                200,
                content=valid_webp + (b"\x00" * (1024 * 1024 + 16)),
                headers={"content-type": "image/webp"},
                url=url,
            ),
        )
        assert client.get(f"/api/urban-draw/chat-sync/attachments/{valid_att}").status_code == 502

        # Status endpoint never leaks raw token
        st1 = client.get("/api/urban-draw/chat-sync/status")
        assert st1.status_code == 200
        assert dev_tok not in st1.text
        assert st1.json()["authorized"] is True
        assert st1.json()["account_key"] == "u_0123456789abcdef"

        # Disconnect -> immediate 404 again
        client.delete("/api/urban-draw/session")
        assert client.get(f"/api/urban-draw/chat-sync/attachments/{valid_att}").status_code == 404


def test_pull_endpoint_caches_by_account_key_and_wipes_on_disconnect_or_switch(
    tmp_path: Path, monkeypatch
) -> None:
    from desktop.backend.routers import urban_draw_chat_sync as chat_sync

    _setup_isolated_env(tmp_path, monkeypatch)
    tok_a = _make_demo_token("ud_dev", "pull_acct_a")
    tok_b = _make_demo_token("ud_dev", "pull_acct_b")
    ak_a = "u_aaaa111122223333"
    ak_b = "u_bbbb444455556666"

    app = create_app()
    with TestClient(app) as client:
        # Unconnected pull skips cleanly
        r_skip = client.post("/api/urban-draw/chat-sync/pull", json={"project_id": "proj_alpha"})
        assert r_skip.status_code == 200
        assert r_skip.json()["status"] == "skipped"

        _connect_device_and_authorize(client, monkeypatch, dev_token=tok_a, device_id="dev_a", account_key=ak_a)

        def _fake_pull(method: str, url: str, **kw):
            params = kw.get("params") or {}
            if url.endswith("/api/chats") and params.get("channel") == "desktop_copilot":
                return _fake_httpx_response(
                    200,
                    {"threads": [{"id": "th_cop_aaaa11112222", "project_id": "proj_alpha", "version": 2}]},
                    url=url,
                )
            if url.endswith("/api/chats/th_cop_aaaa11112222"):
                return _fake_httpx_response(
                    200,
                    {
                        "id": "th_cop_aaaa11112222",
                        "channel": "desktop_copilot",
                        "project_id": "proj_alpha",
                        "version": 2,
                        "messages": [
                            {"id": "mc_1", "role": "user", "created_at": "2026-12-30T08:00:00Z", "text": "云端问题"},
                        ],
                    },
                    url=url,
                )
            if url.endswith("/api/chats") and params.get("channel") == "desktop_studio":
                return _fake_httpx_response(200, {"threads": []}, url=url)
            raise AssertionError(f"Unexpected {method} {url} {params}")

        monkeypatch.setattr(httpx, "request", _fake_pull)
        r_pull = client.post("/api/urban-draw/chat-sync/pull", json={"project_id": "proj_alpha"})
        assert r_pull.status_code == 200
        body = r_pull.json()
        assert body["status"] == "ok"
        assert body["account_key"] == ak_a
        assert body["copilot_count"] == 1
        assert ak_a in chat_sync._REMOTE_CACHE
        assert len(chat_sync.get_chat_sync_coordinator().get_cached_copilot_messages("proj_alpha")) == 1

        # Switching to Account B wipes Account A cache immediately
        client.post(
            "/api/urban-draw/session",
            json={"device_token": tok_b, "device_id": "dev_b", "email_masked": "b***@jiyan.ink"},
        )
        assert chat_sync._REMOTE_CACHE == {}
        assert chat_sync._CLOUD_VERSIONS == {}
        assert chat_sync._UPLOADED_SHA_CACHE == {}
        assert chat_sync.get_chat_sync_coordinator().get_cached_copilot_messages("proj_alpha") == []

        # Reconnect Account B -> Account A never reappears
        _connect_device_and_authorize(client, monkeypatch, dev_token=tok_b, device_id="dev_b", account_key=ak_b)
        assert chat_sync.get_chat_sync_coordinator().get_cached_copilot_messages("proj_alpha") == []

        # Disconnect clears everything
        client.delete("/api/urban-draw/session")
        assert chat_sync._REMOTE_CACHE == {}


def test_copilot_persists_per_project_survives_restart_and_syncs_async(
    tmp_path: Path, monkeypatch
) -> None:
    from desktop.backend.routers import copilot
    from desktop.backend.routers import urban_draw_chat_sync as chat_sync
    from src.core import runtime_adapter

    _setup_isolated_env(tmp_path, monkeypatch)
    monkeypatch.setattr(copilot, "is_llm_configured", lambda: True)
    monkeypatch.setattr(
        copilot,
        "call_llm_engine_stream",
        lambda **kwargs: iter(["根据现行控规，", "建议建筑限高控制在 18m 以内。"]),
    )
    monkeypatch.setattr(
        "src.engines.rag_engine.retrieve_rag_context",
        lambda query, top_k=4: [(0.91, "历史片区限高 18m", "《长春历史街区控规》")],
    )
    monkeypatch.setattr(
        "src.engines.rag_engine.get_decision_verdicts_for_query",
        lambda query, top_k=4: {},
    )

    dev_tok = _make_demo_token("ud_dev", "copilot_sync_1")
    ak = "u_cccc111122223333"
    expected_tid = chat_sync.copilot_thread_id("proj_alpha")

    app = create_app()
    with TestClient(app) as client:
        # 1. Offline / disconnected: local persistence still succeeds with zero errors
        r_stream = client.post(
            "/api/v1/copilot/chat/stream",
            json={"message": "核心地块限高多少？", "active_stage": "07"},
        )
        assert r_stream.status_code == 200
        assert '"type": "done"' in r_stream.text

        sessions_path = tmp_path / "copilot" / "sessions.json"
        assert sessions_path.is_file(), "output/copilot/sessions.json must be created on disk"
        disk_data = json.loads(sessions_path.read_text(encoding="utf-8"))
        assert len(disk_data["proj_alpha"]) == 2
        assert disk_data["proj_alpha"][0]["role"] == "user"
        assert disk_data["proj_alpha"][1]["role"] == "assistant"
        assert disk_data["proj_alpha"][1]["citations"][0]["source"] == "《长春历史街区控规》"
        assert all(m.get("id") and m.get("created_at") for m in disk_data["proj_alpha"])

        # Simulate sidecar restart by wiping volatile runtime_state
        runtime_adapter._PROJECT_STATES.clear()
        r_hist = client.get("/api/v1/copilot/history")
        assert r_hist.status_code == 200
        h_body = r_hist.json()
        assert h_body["status"] == "ok"
        assert len(h_body["history"]) == 2
        assert h_body["history"][1]["citations"][0]["source"] == "《长春历史街区控规》"

        # Project isolation: proj_beta has empty history
        monkeypatch.setattr(runtime_adapter, "_ACTIVE_PROJECT_ID", "proj_beta")
        assert client.get("/api/v1/copilot/history").json()["history"] == []
        monkeypatch.setattr(runtime_adapter, "_ACTIVE_PROJECT_ID", "proj_alpha")

        # 2. Connect ud_dev_ (chats) -> completed exchange pushes asynchronously to desktop_copilot
        _connect_device_and_authorize(client, monkeypatch, dev_token=dev_tok, account_key=ak)
        recorded_ops: list[tuple[str, str, Any]] = []

        def _capture_sync(method: str, url: str, **kw):
            recorded_ops.append((method, url, kw.get("json")))
            if method == "PUT":
                return _fake_httpx_response(200, {"status": "ok", "version": 1}, url=url)
            if method == "DELETE":
                return _fake_httpx_response(200, {"status": "ok"}, url=url)
            raise AssertionError(f"Unexpected {method} {url}")

        monkeypatch.setattr(httpx, "request", _capture_sync)
        r_stream2 = client.post(
            "/api/v1/copilot/chat/stream",
            json={"message": "绿地率要求是什么？", "active_stage": "07"},
        )
        assert r_stream2.status_code == 200
        assert chat_sync.get_chat_sync_coordinator().flush_sync_queue(timeout=5.0)

        put_calls = [(u, b) for m, u, b in recorded_ops if m == "PUT"]
        assert len(put_calls) == 1
        put_url, put_body = put_calls[0]
        assert put_url.endswith(f"/api/chats/{expected_tid}")
        assert put_body["channel"] == "desktop_copilot"
        assert put_body["project_id"] == "proj_alpha"
        assert len(put_body["messages"]) == 4
        assert put_body["messages"][-1]["citations"][0]["source"] == "《长春历史街区控规》"

        # 3. Pulled remote messages merge into GET /history and disappear on disconnect
        with chat_sync._STATE_LOCK:
            chat_sync._REMOTE_CACHE.setdefault(ak, {}).setdefault("desktop_copilot", {})[expected_tid] = {
                "id": expected_tid,
                "channel": "desktop_copilot",
                "project_id": "proj_alpha",
                "version": 2,
                "messages": [
                    {
                        "id": "m_remote_pc2",
                        "role": "user",
                        "created_at": "2026-12-30T23:59:59Z",
                        "text": "另一台电脑上的追问",
                        "citations": [],
                    }
                ],
            }
        merged_hist = client.get("/api/v1/copilot/history").json()["history"]
        assert any(m.get("id") == "m_remote_pc2" for m in merged_hist)
        assert len(merged_hist) == 5

        # 4. DELETE /history clears local disk & enqueues DELETE /api/chats/:id
        r_del = client.delete("/api/v1/copilot/history")
        assert r_del.status_code == 200
        assert r_del.json()["history"] == []
        assert chat_sync.get_chat_sync_coordinator().flush_sync_queue(timeout=5.0)
        assert any(m == "DELETE" and u.endswith(f"/api/chats/{expected_tid}") for m, u, _ in recorded_ops)
        disk_after = json.loads(sessions_path.read_text(encoding="utf-8"))
        assert disk_after.get("proj_alpha", []) == []

        # 5. Upstream 500 error during push NEVER fails local stream or disk write
        monkeypatch.setattr(
            httpx,
            "request",
            lambda method, url, **kw: _fake_httpx_response(500, {"error": "boom"}, url=url),
        )
        r_stream_err = client.post(
            "/api/v1/copilot/chat/stream",
            json={"message": "断网容错测试", "active_stage": "07"},
        )
        assert r_stream_err.status_code == 200
        assert '"type": "done"' in r_stream_err.text
        assert chat_sync.get_chat_sync_coordinator().flush_sync_queue(timeout=5.0)
        assert len(client.get("/api/v1/copilot/history").json()["history"]) == 2
