"""Tests for UltimateDESIGN Desktop cloud chat sync engine, Copilot persistence, and Studio sync."""

from __future__ import annotations

from contextlib import contextmanager
from io import BytesIO
import json
import os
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


def _fake_stream_context(
    status_code: int = 200,
    chunks: list[bytes] | None = None,
    headers: dict[str, str] | None = None,
    consumed_counter: list[int] | None = None,
):
    class _StreamResp:
        def __init__(self) -> None:
            self.status_code = status_code
            self.headers = httpx.Headers(headers or {})

        def iter_bytes(self, chunk_size: int = 16384):
            for c in chunks or []:
                if consumed_counter is not None:
                    consumed_counter[0] += 1
                yield c

    @contextmanager
    def _cm():
        yield _StreamResp()

    return _cm()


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

    # PA palette-with-alpha mode encodes cleanly preserving alpha
    pa_path = tmp_path / "palette_alpha.tiff"
    pa_img = Image.new("RGBA", (64, 48), (10, 120, 200, 128)).convert("PA")
    pa_img.putalpha(128)
    pa_path.write_bytes(b"placeholder")
    orig_open = Image.open
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(Image, "open", lambda p, *a, **kw: pa_img if Path(p) == pa_path else orig_open(p, *a, **kw))
        pa_webp, pw, ph, _ = encode_webp_preview(pa_path)
    assert pa_webp[:4] == b"RIFF" and pa_webp[8:12] == b"WEBP"
    assert (pw, ph) == (64, 48)
    with Image.open(BytesIO(pa_webp)) as decoded_pa:
        assert decoded_pa.mode == "RGBA"


def test_encode_webp_preview_rejects_symlinks_and_junctions(tmp_path: Path, monkeypatch) -> None:
    from desktop.backend.routers import urban_draw_chat_sync as chat_sync

    img_file = _make_png(tmp_path / "real.png", size=(64, 48))
    orig_is_symlink = Path.is_symlink

    def _fake_symlink_file(self: Path) -> bool:
        if self == img_file:
            return True
        return orig_is_symlink(self)

    monkeypatch.setattr(Path, "is_symlink", _fake_symlink_file)
    with pytest.raises(ValueError, match="symlink|junction"):
        chat_sync.encode_webp_preview(img_file)

    def _fake_symlink_parent(self: Path) -> bool:
        if self == img_file.parent:
            return True
        return orig_is_symlink(self)

    monkeypatch.setattr(Path, "is_symlink", _fake_symlink_parent)
    with pytest.raises(ValueError, match="symlink|junction"):
        chat_sync.encode_webp_preview(img_file)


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
                "content": (
                    r"See https://draw.jiyan.ink/docs and http://example.com/a "
                    r"请核查 C:\Users\bob\控规.pdf D:/work/a.png foo \\ bar "
                    r"data:image/png;charset=utf-8;base64,AAAA"
                ),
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
    # URLs preserved 100% untouched while Windows/UNC/POSIX paths & parameterized data URIs scrubbed
    u_text = cop_payload["messages"][0]["text"]
    assert "https://draw.jiyan.ink/docs" in u_text
    assert "http://example.com/a" in u_text
    for bad in ("C:\\", "D:/", "\\\\", "data:image/"):
        assert bad not in cop_dump
    # Citations mapped to chat-storage.ts allowlist (`snippet` instead of `content`)
    cit_out = cop_payload["messages"][1]["citations"][0]
    assert cit_out["source"] == "《控规通则》"
    assert cit_out["snippet"] == "限高 24m"
    assert "content" not in cit_out and "score" not in cit_out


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
                return _fake_httpx_response(
                    200,
                    {"status": "ok", "thread": {"id": "th_cop_test12345678", "version": 5}},
                    url=url,
                )
            if method == "GET":
                return _fake_httpx_response(
                    200,
                    {
                        "status": "ok",
                        "thread": {"id": "th_cop_test12345678", "version": 4, "title": "云端标题"},
                        "data": {
                            "schema_version": 1,
                            "channel": "desktop_copilot",
                            "project_id": "proj_alpha",
                            "title": "旧正文标题",
                            "messages": [
                                {"id": "m_pc2", "role": "user", "created_at": "2026-12-30T08:02:00Z", "text": "From PC 2"},
                            ],
                        },
                        "attachments": [],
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
        # No expected_version supplied -> MUST send expected_version=0 so existing cloud threads trigger 409 merge!
        res = coord.push_thread_with_conflict_retry(
            "desktop_copilot",
            "th_cop_test12345678",
            payload,
        )
        assert res is not None
        assert res["thread"]["version"] == 5
        assert put_attempts == 2
        put_bodies = [body for m, _, body in calls if m == "PUT"]
        assert put_bodies[0]["expected_version"] == 0
        assert put_bodies[1]["expected_version"] == 4
        assert [m["id"] for m in put_bodies[1]["messages"]] == ["m_pc2", "m_pc1"]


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

        def _good_att_stream(method: str, url: str, **kw):
            seen.append({"method": method, "url": url, **kw})
            return _fake_stream_context(
                200,
                chunks=[valid_webp[:20], valid_webp[20:]],
                headers={"content-type": "image/webp", "content-length": str(len(valid_webp))},
            )

        monkeypatch.setattr(httpx, "stream", _good_att_stream)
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
            "stream",
            lambda method, url, **kw: _fake_stream_context(
                200,
                chunks=[b"<svg><script>alert(1)</script></svg>"],
                headers={"content-type": "image/svg+xml"},
            ),
        )
        assert client.get(f"/api/urban-draw/chat-sync/attachments/{valid_att}").status_code == 502

        # Reject declared Content-Length > 1 MB BEFORE reading any chunk
        cl_consumed = [0]
        monkeypatch.setattr(
            httpx,
            "stream",
            lambda method, url, **kw: _fake_stream_context(
                200,
                chunks=[valid_webp],
                headers={"content-type": "image/webp", "content-length": str(1024 * 1024 + 1)},
                consumed_counter=cl_consumed,
            ),
        )
        assert client.get(f"/api/urban-draw/chat-sync/attachments/{valid_att}").status_code == 502
        assert cl_consumed[0] == 0

        # Reject chunked stream exceeding 1 MB immediately without consuming tail chunks
        stream_consumed = [0]
        big_chunks = [b"\x00" * (256 * 1024)] * 10  # 2.5 MB total; must abort at chunk 5
        monkeypatch.setattr(
            httpx,
            "stream",
            lambda method, url, **kw: _fake_stream_context(
                200,
                chunks=[valid_webp] + big_chunks,
                headers={"content-type": "image/webp"},
                consumed_counter=stream_consumed,
            ),
        )
        assert client.get(f"/api/urban-draw/chat-sync/attachments/{valid_att}").status_code == 502
        assert stream_consumed[0] < len(big_chunks) + 1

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
                        "status": "ok",
                        "thread": {
                            "id": "th_cop_aaaa11112222",
                            "channel": "desktop_copilot",
                            "project_id": "proj_alpha",
                            "title": "D1 权威标题",
                            "version": 2,
                        },
                        "data": {
                            "schema_version": 1,
                            "channel": "desktop_copilot",
                            "project_id": "proj_alpha",
                            "title": "旧 R2 标题",
                            "messages": [
                                {"id": "mc_1", "role": "user", "created_at": "2026-12-30T08:00:00Z", "text": "云端问题"},
                            ],
                        },
                        "attachments": [],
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
                return _fake_httpx_response(
                    200,
                    {"status": "ok", "thread": {"id": expected_tid, "version": 1}},
                    url=url,
                )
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
        assert put_body["messages"][-1]["citations"][0]["snippet"] == "历史片区限高 18m"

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


def test_studio_syncs_finalized_turns_style_anchor_and_delete_with_zero_os_paths(
    tmp_path: Path, monkeypatch
) -> None:
    import base64
    import time

    from desktop.backend.routers import nano_banana as nb_router
    from desktop.backend.routers import urban_draw_chat_sync as chat_sync

    _setup_isolated_env(tmp_path, monkeypatch)
    nb_router._clear_relay_pricing_cache()
    dev_tok = _make_demo_token("ud_dev", "studio_sync_01")
    ak = "u_dddd111122223333"
    monkeypatch.setenv("GEMINI_API_BASE_URL", "https://draw.239020.xyz")

    out_png = _make_png(tmp_path / "gen_src.png", size=(320, 200)).read_bytes()
    out_b64 = base64.b64encode(out_png).decode("ascii")

    class _FakeGenResp:
        def __init__(self) -> None:
            self.status_code = 200
            self.headers = {"X-UD-Charged-Yuan": "0.4500", "X-UD-Balance-Yuan": "9.5500"}
            self._payload = {
                "id": "inter_studio_sync_1",
                "steps": [
                    {
                        "type": "model_output",
                        "content": [{"type": "image", "mime_type": "image/png", "data": out_b64}],
                    }
                ],
            }
            self.text = json.dumps(self._payload)

        def json(self) -> dict[str, Any]:
            return self._payload

    monkeypatch.setattr(
        "src.engines.gemini_image_engine.requests.post",
        lambda url, headers, json, timeout: _FakeGenResp(),
    )

    app = create_app()
    with TestClient(app) as client:
        _connect_device_and_authorize(client, monkeypatch, dev_token=dev_tok, device_id="dev_studio_a", account_key=ak)

        att_counter = 0
        cloud_calls: list[dict[str, Any]] = []

        def _fake_cloud(method: str, url: str, **kw):
            nonlocal att_counter
            cloud_calls.append({"method": method, "url": url, "json": kw.get("json"), "data": kw.get("data"), "files": kw.get("files")})
            if method == "POST" and url.endswith("/attachments"):
                att_counter += 1
                return _fake_httpx_response(
                    200,
                    {
                        "status": "ok",
                        "attachment": {"id": f"att_{att_counter:024x}", "width": 320, "height": 200},
                    },
                    url=url,
                )
            if method == "PUT":
                ver = len([c for c in cloud_calls if c["method"] == "PUT"])
                return _fake_httpx_response(
                    200,
                    {"status": "ok", "thread": {"id": expected_tid, "version": ver}},
                    url=url,
                )
            if method == "DELETE":
                return _fake_httpx_response(200, {"status": "ok"}, url=url)
            raise AssertionError(f"Unexpected {method} {url}")

        monkeypatch.setattr(httpx, "request", _fake_cloud)

        # Create session, upload white-model base & style anchor
        sid = client.post("/api/v1/nano-banana/sessions", json={"title": "街区方案"}).json()["session"]["id"]
        expected_tid = chat_sync.studio_thread_id(sid)

        up_ref = client.post(
            "/api/v1/nano-banana/upload",
            files={"file": ("white_model.png", _make_png(tmp_path / "wm.png", size=(200, 140)).read_bytes(), "image/png")},
        )
        up_anc = client.post(
            "/api/v1/nano-banana/upload",
            files={"file": ("anchor.png", _make_png(tmp_path / "anc.png", size=(200, 140), mode="RGBA").read_bytes(), "image/png")},
        )
        assert up_ref.status_code == 200 and up_anc.status_code == 200

        # Pin style anchor via PATCH -> triggers studio sync push
        r_patch = client.patch(
            f"/api/v1/nano-banana/sessions/{sid}",
            json={
                "title": "历史街区更新",
                "style_anchor": {
                    "turn_id": "nb_anc_1",
                    "image_path": up_anc.json()["path"],
                    "image_url": up_anc.json()["url"],
                    "label": "红砖拱廊风格",
                },
            },
        )
        assert r_patch.status_code == 200
        assert chat_sync.get_chat_sync_coordinator().flush_sync_queue(timeout=5.0)
        assert any(c["method"] == "POST" and (c.get("data") or {}).get("kind") == "style_anchor" for c in cloud_calls)

        # Generate image -> finalized turn pushes generated_image + white_model_base previews with zero local paths
        gen = client.post(
            "/api/v1/nano-banana/generate-image",
            json={
                "session_id": sid,
                "prompt": "历史红砖街区晨光写实效果",
                "image_size": "1K",
                "aspect_ratio": "16:9",
                "reference_paths": [up_ref.json()["path"]],
                "strict_gis_anchor": True,
            },
        )
        assert gen.status_code == 200
        job_id = gen.json()["job_id"]
        deadline = time.time() + 8.0
        job_status = ""
        while time.time() < deadline:
            j = client.get(f"/api/v1/system/jobs/{job_id}").json()
            job_status = j.get("status", "")
            if job_status in ("succeeded", "failed", "cancelled"):
                break
            time.sleep(0.05)
        assert job_status == "succeeded"
        assert chat_sync.get_chat_sync_coordinator().flush_sync_queue(timeout=5.0)

        put_calls = [c for c in cloud_calls if c["method"] == "PUT" and c["url"].endswith(f"/api/chats/{expected_tid}")]
        assert len(put_calls) >= 2
        latest_put = put_calls[-1]["json"]
        assert latest_put["channel"] == "desktop_studio"
        assert latest_put["title"] == "历史街区更新"
        assert latest_put["session_meta"]["style_anchor"]["attachment_id"].startswith("att_")
        assert len(latest_put["messages"]) == 1
        turn_msg = latest_put["messages"][0]
        assert turn_msg["role"] == "studio_turn"
        assert turn_msg["studio_meta"]["status"] == "succeeded"
        att_kinds = {a["kind"] for a in turn_msg["attachments"]}
        assert "generated_image" in att_kinds
        assert "white_model_base" in att_kinds

        dumped = json.dumps(latest_put, ensure_ascii=False)
        for forbidden in ("image_path", "source_before_path", "layer_paths", "svg_path", "video_path", "C:\\", "E:\\", "/Users/", "/home/"):
            assert forbidden not in dumped

        # Style anchor image was NOT re-uploaded on the 2nd push (sha256 dedup cache)
        anchor_uploads = [c for c in cloud_calls if c["method"] == "POST" and (c.get("data") or {}).get("kind") == "style_anchor"]
        assert len(anchor_uploads) == 1

        # Delete session -> enqueues DELETE /api/chats/{expected_tid}
        assert client.delete(f"/api/v1/nano-banana/sessions/{sid}").status_code == 200
        assert chat_sync.get_chat_sync_coordinator().flush_sync_queue(timeout=5.0)
        assert any(c["method"] == "DELETE" and c["url"].endswith(f"/api/chats/{expected_tid}") for c in cloud_calls)


def test_studio_pull_merges_remote_preview_blocks_handoff_and_purges_on_disconnect(
    tmp_path: Path, monkeypatch
) -> None:
    from desktop.backend.routers import urban_draw_chat_sync as chat_sync

    _setup_isolated_env(tmp_path, monkeypatch)
    dev_tok = _make_demo_token("ud_dev", "studio_pull_01")
    ak = "u_eeee111122223333"
    remote_att = "att_" + "9" * 24

    app = create_app()
    with TestClient(app) as client:
        # Local session on disk
        local_sid = client.post("/api/v1/nano-banana/sessions", json={"title": "本机画布"}).json()["session"]["id"]

        _connect_device_and_authorize(client, monkeypatch, dev_token=dev_tok, device_id="dev_pc_b", account_key=ak)

        # Pull a remote-only studio session generated on another device (dev_pc_a)
        def _fake_pull(method: str, url: str, **kw):
            params = kw.get("params") or {}
            if url.endswith("/api/chats") and params.get("channel") == "desktop_copilot":
                return _fake_httpx_response(200, {"threads": []}, url=url)
            if url.endswith("/api/chats") and params.get("channel") == "desktop_studio":
                return _fake_httpx_response(
                    200,
                    {
                        "threads": [
                            {
                                "id": "th_stu_nb_remote9999",
                                "project_id": "proj_alpha",
                                "origin_device_id": "dev_pc_a",
                                "title": "另一台电脑的画布",
                                "version": 1,
                                "updated_at": "2026-12-30T12:00:00Z",
                            }
                        ]
                    },
                    url=url,
                )
            if url.endswith("/api/chats/th_stu_nb_remote9999"):
                return _fake_httpx_response(
                    200,
                    {
                        "status": "ok",
                        "thread": {
                            "id": "th_stu_nb_remote9999",
                            "channel": "desktop_studio",
                            "project_id": "proj_alpha",
                            "origin_device_id": "dev_pc_a",
                            "title": "另一台电脑的画布",
                            "model": "gemini-nano-banana-3",
                            "version": 1,
                            "updated_at": "2026-12-30T12:00:00Z",
                        },
                        "data": {
                            "schema_version": 1,
                            "channel": "desktop_studio",
                            "project_id": "proj_alpha",
                            "title": "旧画布标题",
                            "model": "gemini-nano-banana-3",
                            "messages": [
                                {
                                    "id": "nb_remote_turn_1",
                                    "role": "studio_turn",
                                    "created_at": "2026-12-30T12:00:00Z",
                                    "text": "远端设备渲染的鸟瞰方案",
                                    "charged_yuan": "0.4500",
                                    "attachments": [
                                        {
                                            "id": remote_att,
                                            "kind": "generated_image",
                                            "file_name": "render.webp",
                                            "width": 1280,
                                            "height": 720,
                                        }
                                    ],
                                    "studio_meta": {
                                        "studio_mode": "generate",
                                        "model": "gemini-nano-banana-3",
                                        "status": "succeeded",
                                        "image_size": "2K",
                                        "aspect_ratio": "16:9",
                                        "origin_device_id": "dev_pc_a",
                                        "spec_label": "Nano Banana 3 · 2K · 16:9",
                                    },
                                }
                            ],
                        },
                        "attachments": [
                            {
                                "id": remote_att,
                                "kind": "generated_image",
                                "expired": False,
                            }
                        ],
                    },
                    url=url,
                )
            raise AssertionError(f"Unexpected {method} {url}")

        monkeypatch.setattr(httpx, "request", _fake_pull)
        r_pull = client.post("/api/urban-draw/chat-sync/pull", json={"project_id": "proj_alpha"})
        assert r_pull.status_code == 200
        assert r_pull.json()["studio_count"] == 1

        # GET /api/v1/nano-banana/sessions merges local + remote-only session cleanly
        sessions = client.get("/api/v1/nano-banana/sessions").json()["sessions"]
        ids = {s["id"] for s in sessions}
        assert local_sid in ids
        assert "nb_remote9999" in ids

        remote_sess = next(s for s in sessions if s["id"] == "nb_remote9999")
        assert remote_sess["cloud_synced"] is True
        assert len(remote_sess["turns"]) == 1
        rturn = remote_sess["turns"][0]
        assert rturn["local_asset_available"] is False
        assert rturn["cloud_synced"] is True
        assert rturn["image_url"] == f"/api/urban-draw/chat-sync/attachments/{remote_att}"
        assert rturn["image_path"] == ""

        # Remote-only preview turn MUST NOT bypass strict local file checks for Stage 10 / Stage 13 A3!
        r_s10 = client.post(
            "/api/v1/nano-banana/send-to-stage10",
            json={
                "image_path": f"/api/urban-draw/chat-sync/attachments/{remote_att}",
                "turn_id": "nb_remote_turn_1",
                "project_id": "proj_alpha",
                "plot_id": "P1",
                "plot_name": "North",
            },
        )
        assert r_s10.status_code in (409, 422)

        r_atlas = client.post(
            "/api/v1/nano-banana/send-to-atlas",
            json={
                "image_path": f"/api/urban-draw/chat-sync/attachments/{remote_att}",
                "turn_id": "nb_remote_turn_1",
                "project_id": "proj_alpha",
            },
        )
        assert r_atlas.status_code in (409, 422)

        # Disconnecting immediately hides remote-only sessions while preserving local disk sessions!
        client.delete("/api/urban-draw/session")
        sessions_after = client.get("/api/v1/nano-banana/sessions").json()["sessions"]
        ids_after = {s["id"] for s in sessions_after}
        assert local_sid in ids_after
        assert "nb_remote9999" not in ids_after
        assert chat_sync._REMOTE_CACHE == {}


def test_studio_pending_turns_skipped_offline_resilient_and_same_session_merge(
    tmp_path: Path, monkeypatch
) -> None:
    from desktop.backend.routers import nano_banana as nb_router
    from desktop.backend.routers import urban_draw_chat_sync as chat_sync

    _setup_isolated_env(tmp_path, monkeypatch)
    dev_tok = _make_demo_token("ud_dev", "studio_edge_01")
    ak = "u_ffff111122223333"
    remote_att = "att_" + "7" * 24

    app = create_app()
    with TestClient(app) as client:
        _connect_device_and_authorize(client, monkeypatch, dev_token=dev_tok, device_id="dev_edge", account_key=ak)

        calls: list[tuple[str, str]] = []

        def _fail_upstream(method: str, url: str, **kw):
            calls.append((method, url))
            raise httpx.ConnectError("cloud offline")

        monkeypatch.setattr(httpx, "request", _fail_upstream)

        # 1. Pending turn must NOT enqueue any cloud push
        sid = "nb_pending001"
        nb_router._ensure_session_and_append_turn(
            sid,
            {"id": "nb_turn_pend", "kind": "image", "status": "pending", "prompt": "running", "created_at": "2026-12-30T09:00:00Z"},
            default_title="挂起测试",
        )
        assert chat_sync.get_chat_sync_coordinator().flush_sync_queue(timeout=5.0)
        assert calls == []

        # 2. Failed finalized turn enqueues push; offline ConnectError never breaks local disk write
        nb_router._ensure_session_and_append_turn(
            sid,
            {"id": "nb_turn_fail", "kind": "image", "status": "failed", "prompt": "bad", "notes": "error", "created_at": "2026-12-30T09:01:00Z"},
            default_title="挂起测试",
        )
        assert chat_sync.get_chat_sync_coordinator().flush_sync_queue(timeout=5.0)
        assert len(calls) == 1
        local_sessions = json.loads((tmp_path / "nano_banana" / "sessions.json").read_text(encoding="utf-8"))
        assert any(s["id"] == sid for s in local_sessions)

        # 3. Same-session merge: local full-res turn + remote-only turn from another PC
        local_img = _make_png(tmp_path / "nano_banana" / "outputs" / "nb_local_ok.png", size=(120, 80))
        nb_router._ensure_session_and_append_turn(
            sid,
            {
                "id": "nb_local_ok",
                "kind": "image",
                "prompt": "本机原图",
                "image_path": str(local_img),
                "image_url": "/output/nano_banana/outputs/nb_local_ok.png",
                "created_at": "2026-12-30T09:02:00Z",
            },
            default_title="挂起测试",
        )
        tid = chat_sync.studio_thread_id(sid)
        with chat_sync._STATE_LOCK:
            chat_sync._REMOTE_CACHE.setdefault(ak, {}).setdefault("desktop_studio", {})[tid] = {
                "id": tid,
                "channel": "desktop_studio",
                "project_id": "proj_alpha",
                "origin_device_id": "dev_other",
                "title": "挂起测试",
                "updated_at": "2026-12-30T09:05:00Z",
                "messages": [
                    {
                        "id": "nb_other_pc_turn",
                        "role": "studio_turn",
                        "created_at": "2026-12-30T09:05:00Z",
                        "text": "另一台电脑追加的方案",
                        "attachments": [
                            {"id": remote_att, "kind": "generated_image", "file_name": "p.webp", "width": 800, "height": 600}
                        ],
                        "studio_meta": {"studio_mode": "generate", "kind": "image", "status": "succeeded"},
                    }
                ],
            }

        merged = client.get("/api/v1/nano-banana/sessions").json()["sessions"]
        sess_obj = next(s for s in merged if s["id"] == sid)
        assert sess_obj["cloud_synced"] is True
        by_tid = {t["id"]: t for t in sess_obj["turns"]}
        assert by_tid["nb_local_ok"]["local_asset_available"] is True
        assert by_tid["nb_other_pc_turn"]["local_asset_available"] is False
        assert by_tid["nb_other_pc_turn"]["image_url"] == f"/api/urban-draw/chat-sync/attachments/{remote_att}"

        # Remote turn was NOT written into local sessions.json on disk
        disk_raw = (tmp_path / "nano_banana" / "sessions.json").read_text(encoding="utf-8")
        assert "nb_other_pc_turn" not in disk_raw


def test_critical_1_and_important_5_multi_pc_merge_preserves_remote_turns_and_style_anchor(
    tmp_path: Path, monkeypatch
) -> None:
    from desktop.backend.routers import urban_draw_chat_sync as chat_sync

    _setup_isolated_env(tmp_path, monkeypatch)
    dev_tok = _make_demo_token("ud_dev", "multi_pc_01")
    ak = "u_1111222233334444"
    remote_anc_att = "att_" + "c" * 24
    remote_turn_att = "att_" + "d" * 24
    sid = "nb_shared01"
    tid = chat_sync.studio_thread_id(sid)

    app = create_app()
    with TestClient(app) as client:
        _connect_device_and_authorize(client, monkeypatch, dev_token=dev_tok, device_id="dev_pc2", account_key=ak)

        puts: list[dict[str, Any]] = []
        put_count = 0

        def _fake_cloud(method: str, url: str, **kw):
            nonlocal put_count
            if method == "PUT":
                put_count += 1
                puts.append(dict(kw.get("json") or {}))
                if put_count == 1:
                    return _fake_httpx_response(409, {"code": "VERSION_CONFLICT", "current_version": 2}, url=url)
                return _fake_httpx_response(
                    200,
                    {"status": "ok", "thread": {"id": tid, "version": put_count + 1, "title": "共享画布"}},
                    url=url,
                )
            if method == "GET" and url.endswith(f"/api/chats/{tid}"):
                return _fake_httpx_response(
                    200,
                    {
                        "status": "ok",
                        "thread": {"id": tid, "channel": "desktop_studio", "version": 2, "title": "共享画布"},
                        "data": {
                            "schema_version": 1,
                            "channel": "desktop_studio",
                            "project_id": "proj_alpha",
                            "title": "旧标题",
                            "session_meta": {
                                "project_name": "proj_alpha",
                                "style_anchor": {
                                    "turn_id": "nb_pc1_t1",
                                    "attachment_id": remote_anc_att,
                                    "label": "PC1 锚点",
                                },
                            },
                            "messages": [
                                {
                                    "id": "nb_pc1_t1",
                                    "role": "studio_turn",
                                    "created_at": "2026-12-30T08:00:00Z",
                                    "text": "PC1 渲染",
                                    "attachments": [{"id": remote_turn_att, "kind": "generated_image", "file_name": "p1.webp"}],
                                    "studio_meta": {"studio_mode": "generate", "status": "succeeded"},
                                }
                            ],
                        },
                        "attachments": [],
                    },
                    url=url,
                )
            raise AssertionError(f"Unexpected {method} {url}")

        monkeypatch.setattr(httpx, "request", _fake_cloud)
        coord = chat_sync.get_chat_sync_coordinator()

        # First push from PC2 (no local style_anchor, no cached version):
        # sends expected_version=0 -> 409 -> merges PC1 turn + PC1 style_anchor -> commits v3 & updates _REMOTE_CACHE!
        res1 = coord.sync_studio_session_now(
            {
                "id": sid,
                "title": "共享画布",
                "turns": [{"id": "nb_pc2_t2", "kind": "image", "prompt": "PC2 渲染", "created_at": "2026-12-30T08:05:00Z"}],
            },
            project_id="proj_alpha",
        )
        assert res1 is not None
        assert puts[0]["expected_version"] == 0
        assert puts[1]["expected_version"] == 2
        assert [m["id"] for m in puts[1]["messages"]] == ["nb_pc1_t1", "nb_pc2_t2"]
        assert puts[1]["session_meta"]["style_anchor"]["attachment_id"] == remote_anc_att

        # Second local push from PC2 (local session still has only PC2 turns + no local style_anchor):
        # MUST merge from updated _REMOTE_CACHE so PC1 turn & style_anchor are NEVER dropped!
        res2 = coord.sync_studio_session_now(
            {
                "id": sid,
                "title": "共享画布",
                "turns": [
                    {"id": "nb_pc2_t2", "kind": "image", "prompt": "PC2 渲染", "created_at": "2026-12-30T08:05:00Z"},
                    {"id": "nb_pc2_t3", "kind": "image", "prompt": "PC2 精修", "created_at": "2026-12-30T08:10:00Z"},
                ],
            },
            project_id="proj_alpha",
        )
        assert res2 is not None
        assert puts[2]["expected_version"] == 3
        assert [m["id"] for m in puts[2]["messages"]] == ["nb_pc1_t1", "nb_pc2_t2", "nb_pc2_t3"]
        assert puts[2]["session_meta"]["style_anchor"]["attachment_id"] == remote_anc_att


def test_critical_2_job_level_epoch_and_account_guard_blocks_cross_account_writes(
    tmp_path: Path, monkeypatch
) -> None:
    from desktop.backend.routers import urban_draw_chat_sync as chat_sync

    _setup_isolated_env(tmp_path, monkeypatch)
    tok_a = _make_demo_token("ud_dev", "guard_acct_a")
    tok_b = _make_demo_token("ud_dev", "guard_acct_b")
    ak_a = "u_aaaa999900001111"
    ak_b = "u_bbbb999900002222"

    app = create_app()
    with TestClient(app) as client:
        _connect_device_and_authorize(client, monkeypatch, dev_token=tok_a, device_id="dev_a", account_key=ak_a)
        ctx_a = urban_draw.get_chat_sync_auth_context()
        epoch_a = int(ctx_a["epoch"])

        # Switch to Account B before executing a job captured under Account A
        _connect_device_and_authorize(client, monkeypatch, dev_token=tok_b, device_id="dev_b", account_key=ak_b)

        seen_tokens: list[str] = []

        def _forbid_cross_account(method: str, url: str, **kw):
            seen_tokens.append(str((kw.get("headers") or {}).get("Authorization") or ""))
            return _fake_httpx_response(200, {"status": "ok"}, url=url)

        monkeypatch.setattr(httpx, "request", _forbid_cross_account)
        coord = chat_sync.get_chat_sync_coordinator()
        assert coord.sync_copilot_session_now(
            "proj_alpha",
            [{"id": "m_a", "role": "user", "content": "Account A secret", "created_at": "2026-12-30T08:00:00Z"}],
            expected_epoch=epoch_a,
            expected_account_key=ak_a,
        ) is None
        assert coord.delete_thread(
            "desktop_copilot",
            chat_sync.copilot_thread_id("proj_alpha"),
            expected_epoch=epoch_a,
            expected_account_key=ak_a,
        ) is False
        assert seen_tokens == []

        # Also test mid-flight account switch AFTER initial 409 PUT before refetch GET:
        _connect_device_and_authorize(client, monkeypatch, dev_token=tok_a, device_id="dev_a", account_key=ak_a)
        mid_calls: list[tuple[str, str]] = []

        def _switch_during_409(method: str, url: str, **kw):
            mid_calls.append((method, str((kw.get("headers") or {}).get("Authorization") or "")))
            if method == "PUT":
                # Simulate Account B taking over mid-flight while PUT returned 409
                with urban_draw._SESSION_LOCK:
                    urban_draw._DEVICE_SESSION = {
                        "device_token": tok_b,
                        "device_id": "dev_b",
                        "api_base_url": urban_draw.TRUSTED_API_ORIGIN,
                        "web_base_url": urban_draw.TRUSTED_WEB_ORIGIN,
                    }
                    urban_draw._SESSION_EPOCH += 1
                return _fake_httpx_response(409, {"code": "VERSION_CONFLICT", "current_version": 2}, url=url)
            raise AssertionError("Must NOT issue GET or retry PUT after epoch changed mid-flight!")

        monkeypatch.setattr(httpx, "request", _switch_during_409)
        payload = chat_sync.sanitize_copilot_session_for_cloud(
            "proj_alpha",
            [{"id": "m_mid", "role": "user", "content": "mid-flight", "created_at": "2026-12-30T08:00:00Z"}],
        )
        assert coord.push_thread_with_conflict_retry("desktop_copilot", "th_cop_midflight0001", payload) is None
        assert len(mid_calls) == 1


def test_critical_5_per_thread_sha_cache_uploads_distinct_rows_across_threads(
    tmp_path: Path, monkeypatch
) -> None:
    from desktop.backend.routers import urban_draw_chat_sync as chat_sync

    _setup_isolated_env(tmp_path, monkeypatch)
    dev_tok = _make_demo_token("ud_dev", "sha_per_thread")
    ak = "u_5555666677778888"
    img_path = _make_png(tmp_path / "shared_anchor.png", size=(160, 120))

    app = create_app()
    with TestClient(app) as client:
        _connect_device_and_authorize(client, monkeypatch, dev_token=dev_tok, account_key=ak)
        uploads: list[str] = []

        def _fake_upload(method: str, url: str, **kw):
            assert method == "POST"
            uploads.append(url)
            return _fake_httpx_response(
                200,
                {"status": "ok", "attachment": {"id": f"att_{len(uploads):024x}", "width": 160, "height": 120}},
                url=url,
            )

        monkeypatch.setattr(httpx, "request", _fake_upload)
        coord = chat_sync.get_chat_sync_coordinator()

        # Thread A: upload twice -> 1 POST (deduped within Thread A)
        a1 = coord.upload_preview_attachment("th_stu_thread_aaaa", img_path, kind="style_anchor")
        a2 = coord.upload_preview_attachment("th_stu_thread_aaaa", img_path, kind="style_anchor")
        assert a1 is not None and a2 is not None and a1["id"] == a2["id"]
        assert len(uploads) == 1

        # Thread B: same bytes MUST issue a POST for Thread B so D1 creates Thread B's chat_attachments row!
        b1 = coord.upload_preview_attachment("th_stu_thread_bbbb", img_path, kind="style_anchor")
        assert b1 is not None and b1["id"] != a1["id"]
        assert len(uploads) == 2
        assert uploads[0].endswith("/api/chats/th_stu_thread_aaaa/attachments")
        assert uploads[1].endswith("/api/chats/th_stu_thread_bbbb/attachments")


def test_important_1_2_3_wire_match_citations_video_title_overlay_and_expired_attachments() -> None:
    from desktop.backend.routers import urban_draw_chat_sync as chat_sync

    # 1. Copilot citations roundtrip (`content` -> `snippet` -> `content`)
    cop = chat_sync.sanitize_copilot_session_for_cloud(
        "proj_alpha",
        [
            {
                "id": "m_cit",
                "role": "assistant",
                "content": "遵循限高要求",
                "created_at": "2026-12-30T08:00:00Z",
                "citations": [{"source": "《通则》", "content": "限高 18 米", "title": "条款 3.2", "index": 1}],
            }
        ],
    )
    assert cop["messages"][0]["citations"] == [
        {"source": "《通则》", "title": "条款 3.2", "snippet": "限高 18 米", "index": 1}
    ]
    restored = chat_sync.cloud_messages_to_copilot_history(cop["messages"])
    assert restored[0]["citations"][0]["content"] == "限高 18 米"
    assert restored[0]["citations"][0]["source"] == "《通则》"

    # 2. Studio video resolution pushed + restored when server strips `kind`/`model_label`
    vid_payload = chat_sync.sanitize_studio_session_for_cloud(
        {
            "id": "nb_vid_01",
            "title": "视频演示",
            "turns": [
                {
                    "id": "omni_turn_1",
                    "kind": "video",
                    "mode": "text_to_video",
                    "model": "gemini-omni-1.2-flash",
                    "model_label": "Omni 1.2 Flash",
                    "resolution": "720p",
                    "duration_sec": 8,
                    "aspect_ratio": "16:9",
                    "prompt": "无人机鸟瞰",
                    "created_at": "2026-12-30T09:00:00Z",
                }
            ],
        },
        {},
        "dev_vid",
    )
    smeta_sent = vid_payload["messages"][0]["studio_meta"]
    assert smeta_sent["resolution"] == "720p"
    assert smeta_sent["has_local_video"] is True
    assert smeta_sent["spec_label"].startswith("Omni 1.2 Flash")

    # 3. Authoritative D1 `thread.title` overrides stale R2 `data.title`, and `expired: true` omits preview URLs
    att_live = "att_" + "1" * 24
    att_expired = "att_" + "2" * 24
    att_anc_expired = "att_" + "3" * 24
    raw_envelope = {
        "status": "ok",
        "thread": {
            "id": "th_stu_nb_vid_01",
            "channel": "desktop_studio",
            "project_id": "proj_alpha",
            "origin_device_id": "dev_vid",
            "title": "D1 重命名后新标题",
            "version": 4,
            "updated_at": "2026-12-30T10:00:00Z",
        },
        "data": {
            "schema_version": 1,
            "channel": "desktop_studio",
            "project_id": "proj_alpha",
            "title": "R2 旧标题",
            "session_meta": {
                "style_anchor": {"turn_id": "t_old", "attachment_id": att_anc_expired, "label": "过期锚点"}
            },
            "messages": [
                {
                    "id": "t_expired_img",
                    "role": "studio_turn",
                    "created_at": "2026-12-30T09:00:00Z",
                    "text": "过期效果图",
                    "attachments": [
                        {"id": att_expired, "kind": "generated_image", "file_name": "a.webp"},
                        {"id": att_live, "kind": "white_model_base", "file_name": "b.webp"},
                    ],
                    "studio_meta": {
                        "studio_mode": "generate",
                        "model": "gemini-nano-banana-3",
                        "status": "succeeded",
                        "image_size": "2K",
                        "spec_label": "Nano Banana 3 · 2K · 16:9",
                    },
                },
                {
                    "id": "omni_turn_1",
                    "role": "studio_turn",
                    "created_at": "2026-12-30T09:05:00Z",
                    "text": "无人机鸟瞰",
                    "attachments": [],
                    "studio_meta": {
                        "studio_mode": "text_to_video",
                        "model": "gemini-omni-1.2-flash",
                        "status": "succeeded",
                        "resolution": "720p",
                        "duration_sec": 8,
                        "has_local_video": True,
                        "spec_label": "Omni 1.2 Flash · 720p · 16:9",
                    },
                },
            ],
        },
        "attachments": [
            {"id": att_expired, "kind": "generated_image", "expired": True},
            {"id": att_live, "kind": "white_model_base", "expired": False},
            {"id": att_anc_expired, "kind": "style_anchor", "expired": True},
        ],
    }
    detail = chat_sync._extract_thread_detail(raw_envelope)
    assert detail["title"] == "D1 重命名后新标题"
    sess = chat_sync.remote_thread_to_studio_session(detail)
    assert sess["title"] == "D1 重命名后新标题"
    assert sess["style_anchor"]["image_url"] == ""
    t_img, t_vid = sess["turns"]
    assert t_img["image_url"] == ""
    assert t_img["source_before_url"] == f"/api/urban-draw/chat-sync/attachments/{att_live}"
    assert t_img["model_label"] == "Nano Banana 3"
    assert t_vid["kind"] == "video"
    assert t_vid["resolution"] == "720p"
    assert t_vid["model_label"] == "Omni 1.2 Flash"


def test_important_5_queue_ordering_push_delete_push_and_401_wallet_revocation_flush(
    tmp_path: Path, monkeypatch
) -> None:
    from desktop.backend.routers import urban_draw_chat_sync as chat_sync

    _setup_isolated_env(tmp_path, monkeypatch)
    dev_tok = _make_demo_token("ud_dev", "queue_ord_01")
    ak = "u_9999888877776666"

    app = create_app()
    with TestClient(app) as client:
        _connect_device_and_authorize(client, monkeypatch, dev_token=dev_tok, account_key=ak)

        coord = chat_sync.ChatSyncCoordinator()
        gate = threading.Event()
        blocker_entered = threading.Event()
        executed: list[tuple[str, str]] = []

        def _controlled_exec(job: dict[str, Any]) -> None:
            if job.get("op") == "blocker":
                blocker_entered.set()
                gate.wait(timeout=5.0)
                return
            executed.append((str(job.get("op")), str(job.get("title") or "")))

        monkeypatch.setattr(coord, "_execute_job", _controlled_exec)

        # Hold worker on a blocker so push(1) -> delete -> push(2) all queue deterministically
        coord._enqueue_job("push", "desktop_copilot", "th_cop_blocker00001", {"op": "blocker"})
        assert blocker_entered.wait(timeout=3.0)

        coord.enqueue_copilot_push("proj_alpha", [{"id": "m1", "role": "user", "content": "v1"}], title="obsolete_push_1")
        coord.enqueue_copilot_delete("proj_alpha")
        coord.enqueue_copilot_push("proj_alpha", [{"id": "m2", "role": "user", "content": "v2"}], title="fresh_push_2")

        gate.set()
        assert coord.flush_sync_queue(timeout=5.0)
        # Obsolete push 1 was cancelled by delete; DELETE runs strictly BEFORE fresh push 2!
        assert executed == [
            ("delete_copilot", ""),
            ("push_copilot", "fresh_push_2"),
        ]

        # Minor-11: 401 wallet revocation immediately clears _REMOTE_CACHE via session reset listener
        with chat_sync._STATE_LOCK:
            chat_sync._REMOTE_CACHE[ak] = {"desktop_copilot": {"th_cop_111122223333": {"id": "th_cop_111122223333"}}}
        monkeypatch.setattr(
            httpx,
            "request",
            lambda method, url, **kw: _fake_httpx_response(401, {"error": "revoked"}, url=url),
        )
        w_revoked = client.get("/api/urban-draw/wallet").json()
        assert w_revoked["auth_expired"] is True
        assert chat_sync._REMOTE_CACHE == {}


def test_pull_version_match_fast_path_writes_renamed_title_back_to_remote_cache(
    tmp_path: Path, monkeypatch
) -> None:
    from desktop.backend.routers import urban_draw_chat_sync as chat_sync

    _setup_isolated_env(tmp_path, monkeypatch)
    dev_tok = _make_demo_token("ud_dev", "title_writeback_01")
    ak = "u_7777666655554444"
    tid = "th_stu_nb_rename_wb"

    app = create_app()
    with TestClient(app) as client:
        _connect_device_and_authorize(client, monkeypatch, dev_token=dev_tok, account_key=ak)

        with chat_sync._STATE_LOCK:
            chat_sync._REMOTE_CACHE.setdefault(ak, {}).setdefault("desktop_studio", {})[tid] = {
                "id": tid,
                "channel": "desktop_studio",
                "project_id": "proj_alpha",
                "title": "旧画布标题",
                "version": 3,
                "updated_at": "2026-12-30T08:00:00Z",
                "messages": [],
            }
            chat_sync._CLOUD_VERSIONS[(ak, tid)] = 3

        detail_fetches = 0

        def _fake_list_only(method: str, url: str, **kw):
            nonlocal detail_fetches
            if url.endswith("/api/chats"):
                return _fake_httpx_response(
                    200,
                    {
                        "threads": [
                            {
                                "id": tid,
                                "channel": "desktop_studio",
                                "project_id": "proj_alpha",
                                "title": "网页端重命名后的标题",
                                "version": 3,
                            }
                        ]
                    },
                    url=url,
                )
            detail_fetches += 1
            raise AssertionError(f"Version-match fast path must not fetch detail: {method} {url}")

        monkeypatch.setattr(httpx, "request", _fake_list_only)

        coord = chat_sync.get_chat_sync_coordinator()
        pulled = coord.pull_channel_threads("desktop_studio", "")
        assert detail_fetches == 0
        assert len(pulled) == 1
        assert pulled[0]["title"] == "网页端重命名后的标题"

        # Subsequent cache read (e.g. GET /api/v1/nano-banana/sessions) sees the written-back title too
        with chat_sync._STATE_LOCK:
            assert chat_sync._REMOTE_CACHE[ak]["desktop_studio"][tid]["title"] == "网页端重命名后的标题"
        cached_sessions = coord.get_cached_studio_sessions()
        assert len(cached_sessions) == 1
        assert cached_sessions[0]["title"] == "网页端重命名后的标题"


def test_delete_remote_only_studio_session_clears_cache_and_enqueues_cloud_delete(
    tmp_path: Path, monkeypatch
) -> None:
    from desktop.backend.routers import urban_draw_chat_sync as chat_sync

    _setup_isolated_env(tmp_path, monkeypatch)
    dev_tok = _make_demo_token("ud_dev", "del_remote_01")
    ak = "u_9999888877776666"
    remote_sid = "nb_remote_del1"
    tid = chat_sync.studio_thread_id(remote_sid)

    app = create_app()
    with TestClient(app) as client:
        _connect_device_and_authorize(client, monkeypatch, dev_token=dev_tok, device_id="dev_pc2", account_key=ak)

        with chat_sync._STATE_LOCK:
            chat_sync._REMOTE_CACHE.setdefault(ak, {}).setdefault("desktop_studio", {})[tid] = {
                "id": tid,
                "channel": "desktop_studio",
                "project_id": "proj_alpha",
                "origin_device_id": "dev_pc1",
                "title": "远端同步画布",
                "version": 1,
                "updated_at": "2026-12-30T09:00:00Z",
                "messages": [],
            }

        delete_calls: list[tuple[str, str]] = []

        def _fake_del(method: str, url: str, **kw):
            delete_calls.append((method, url))
            return _fake_httpx_response(200, {"status": "ok"}, url=url)

        monkeypatch.setattr(httpx, "request", _fake_del)

        before = client.get("/api/v1/nano-banana/sessions").json()["sessions"]
        assert any(s["id"] == remote_sid for s in before)

        res = client.delete(f"/api/v1/nano-banana/sessions/{remote_sid}")
        assert res.status_code == 200
        assert res.json()["deleted"] == remote_sid

        after = client.get("/api/v1/nano-banana/sessions").json()["sessions"]
        assert not any(s["id"] == remote_sid for s in after)

        assert chat_sync.get_chat_sync_coordinator().flush_sync_queue(timeout=5.0)
        assert len(delete_calls) == 1
        assert delete_calls[0][0] == "DELETE"
        assert delete_calls[0][1].endswith(f"/api/chats/{tid}")
