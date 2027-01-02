"""Phase 1 Red-Team Security Hardening Regression Suite.

Covers:
1. Zip Slip, absolute path, Windows reserved name, symlink, forged zip-bomb, and upload size caps.
2. FastAPI CORS hardening (reject Origin: null / file:// / app://evil), DNS Rebinding Host guard,
   and /output static file session-token enforcement.
3. Safe numpy .npz + .meta.json RAG embedding cache round-trip with zero pickle usage.
"""

from __future__ import annotations

import io
import json
from pathlib import Path
import stat
import sys
import zipfile

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) in sys.path:
    sys.path.remove(str(_REPO_ROOT))
sys.path.insert(0, str(_REPO_ROOT))

from fastapi import FastAPI
from fastapi.testclient import TestClient
import numpy as np
import pytest

from desktop.backend.main import create_app
from desktop.backend.routers import site_assets
from src.config.paths import get_writable_output_dir
from src.utils.safe_zip import _validate_zip_entry_name, safe_extract_zip


def _make_zip_bytes(entries: list[tuple[str, bytes, int | None]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data, ext_attr in entries:
            zi = zipfile.ZipInfo(name)
            zi.compress_type = zipfile.ZIP_DEFLATED
            if ext_attr is not None:
                zi.external_attr = ext_attr
            zf.writestr(zi, data)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 1. Safe ZIP Extraction & Upload Cap Tests
# ---------------------------------------------------------------------------


def test_safe_extract_zip_valid_archive(tmp_path: Path) -> None:
    archive = tmp_path / "good.zip"
    archive.write_bytes(
        _make_zip_bytes([
            ("layers/plot.geojson", b'{"type":"FeatureCollection","features":[]}', None),
            ("layers/readme.txt", b"ok", None),
        ])
    )
    out = tmp_path / "out"
    extracted = safe_extract_zip(archive, out)
    assert len(extracted) == 2
    assert (out / "layers" / "plot.geojson").read_text(encoding="utf-8").startswith("{")
    assert (out / "layers" / "readme.txt").read_text(encoding="utf-8") == "ok"


@pytest.mark.parametrize(
    "malicious_name",
    [
        "../../evil.txt",
        "subdir/../../../escape.txt",
        "..\\..\\win_escape.txt",
        "C:/evil.txt",
        "C:\\evil.txt",
        "/etc/passwd",
        "\\Windows\\System32\\evil.dll",
        "sub/CON.txt",
        "NUL",
        "stream.txt:hidden",
    ],
)
def test_safe_extract_zip_rejects_traversal_and_illegal_paths(tmp_path: Path, malicious_name: str) -> None:
    archive = tmp_path / "bad.zip"
    archive.write_bytes(_make_zip_bytes([(malicious_name, b"pwned", None)]))
    out = tmp_path / "out"
    with pytest.raises(ValueError):
        safe_extract_zip(archive, out)
    assert not (tmp_path / "evil.txt").exists()
    assert not (tmp_path.parent / "evil.txt").exists()


def test_safe_extract_zip_validator_rejects_empty_and_nul_names() -> None:
    with pytest.raises(ValueError):
        _validate_zip_entry_name("")
    with pytest.raises(ValueError):
        _validate_zip_entry_name("foo\x00bar.txt")


def test_safe_extract_zip_rejects_symlink_entry(tmp_path: Path) -> None:
    archive = tmp_path / "symlink.zip"
    symlink_attr = (stat.S_IFLNK | 0o777) << 16
    archive.write_bytes(_make_zip_bytes([("link.shp", b"/etc/passwd", symlink_attr)]))
    out = tmp_path / "out"
    with pytest.raises(ValueError, match="符号链接"):
        safe_extract_zip(archive, out)
    assert not (out / "link.shp").exists()


def test_safe_extract_zip_rejects_zip_bomb_and_max_files(tmp_path: Path) -> None:
    # 1. Exceeds max_total_bytes (both declared and actual streamed bytes)
    bomb_archive = tmp_path / "bomb.zip"
    bomb_archive.write_bytes(_make_zip_bytes([("big.txt", b"A" * 8192, None)]))
    with pytest.raises(ValueError, match="体积"):
        safe_extract_zip(bomb_archive, tmp_path / "out1", max_total_bytes=4096, max_single_file_bytes=4096)
    assert not (tmp_path / "out1" / "big.txt").exists()

    # 2. Forged ZIP header (header claims 10 bytes, actual decompressed stream exceeds cap)
    # Use high-entropy bytes so compress_size > 4096 and streaming cap triggers before deflate EOF/CRC.
    forged_archive = tmp_path / "forged.zip"
    payload = bytes(((i * 73 + (i >> 3) * 19) & 0xFF) for i in range(16_384))
    forged_bytes = bytearray(_make_zip_bytes([("forged.txt", payload, None)]))
    # Patch uncompressed size at exact local file header offset (+22) and central directory offset (+24)
    lh_idx = forged_bytes.index(b"PK\x03\x04")
    cd_idx = forged_bytes.index(b"PK\x01\x02")
    forged_bytes[lh_idx + 22 : lh_idx + 26] = (10).to_bytes(4, "little")
    forged_bytes[cd_idx + 24 : cd_idx + 28] = (10).to_bytes(4, "little")
    forged_archive.write_bytes(bytes(forged_bytes))
    out_forged = tmp_path / "out_forged"
    with pytest.raises((ValueError, zipfile.BadZipFile)):
        safe_extract_zip(forged_archive, out_forged, max_total_bytes=1024, max_single_file_bytes=1024)
    assert not (out_forged / "forged.txt").exists()

    # 3. Exceeds max_files
    many_archive = tmp_path / "many.zip"
    many_archive.write_bytes(_make_zip_bytes([(f"f{i}.txt", b"x", None) for i in range(6)]))
    with pytest.raises(ValueError, match="条目数量"):
        safe_extract_zip(many_archive, tmp_path / "out_many", max_files=3)


def test_site_assets_unpack_and_panel_reject_zip_slip(tmp_path: Path) -> None:
    malicious_zip_bytes = _make_zip_bytes([("../../escape.shp", b"bad", None)])
    malicious_zip = tmp_path / "evil.zip"
    malicious_zip.write_bytes(malicious_zip_bytes)

    with pytest.raises(ValueError):
        site_assets._unpack_vector_zip(malicious_zip, tmp_path / "stage")

    sys.modules.setdefault("streamlit", type(sys)("streamlit_mock"))
    from src.ui.site_ingestion_panel import parse_shapefile_zip

    with pytest.raises(ValueError):
        parse_shapefile_zip(malicious_zip_bytes)


def test_upload_endpoint_enforces_streaming_size_cap_and_cleans_up(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)

    class _DummyEngine:
        def _project_dir(self, _pid: str) -> Path:
            return tmp_path

    monkeypatch.setattr("src.core.spatial_engine_v2.get_spatial_engine_v2", lambda: _DummyEngine())
    monkeypatch.setattr(site_assets, "get_active_project_id", lambda: "test_proj")
    monkeypatch.setattr(site_assets, "MAX_UPLOAD_BYTES", 2048)
    monkeypatch.setattr(site_assets, "_UPLOAD_CHUNK_BYTES", 512)
    monkeypatch.delenv("UD_SESSION_TOKEN", raising=False)

    mini_app = FastAPI()
    mini_app.include_router(site_assets.router)
    with TestClient(mini_app) as client:
        resp = client.post(
            "/api/v1/assets/ingest/upload",
            data={"project_id": "test_proj", "layer_type": "boundary"},
            files={"file": ("huge.geojson", b"X" * 4096)},
        )
    assert resp.status_code == 413
    # Verify partial temp file was cleaned up
    leftover_files = [p for p in raw_dir.rglob("*") if p.is_file()]
    assert leftover_files == []


# ---------------------------------------------------------------------------
# 2. FastAPI CORS, DNS Rebinding Host Guard, and /output Token Auth
# ---------------------------------------------------------------------------


def test_fastapi_cors_rejects_null_and_file_origins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("UD_SESSION_TOKEN", raising=False)
    app = create_app()
    with TestClient(app) as client:
        for bad_origin in ("null", "file://", "file:///C:/evil.html", "app://evil", "https://evil.com"):
            res = client.get("/api/v1/system/health", headers={"Origin": bad_origin})
            assert res.status_code == 200
            assert "access-control-allow-origin" not in {k.lower() for k in res.headers.keys()}, (
                f"Disallowed origin {bad_origin!r} must not receive ACAO header"
            )

        for good_origin in ("http://127.0.0.1:5173", "http://localhost:4173", "app://ultimatedesign"):
            res = client.get("/api/v1/system/health", headers={"Origin": good_origin})
            assert res.status_code == 200
            assert res.headers.get("access-control-allow-origin") == good_origin


def test_fastapi_host_header_dns_rebinding_protection(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("UD_SESSION_TOKEN", raising=False)
    app = create_app()
    with TestClient(app) as client:
        for bad_host in ("evil.attacker.com", "127.0.0.1.evil.com", "localhost.evil.com:8765", "127.0.0.1:abc"):
            res = client.get("/api/v1/system/health", headers={"Host": bad_host})
            assert res.status_code == 403, f"Expected 403 for Host={bad_host!r}, got {res.status_code}"
            assert "Host" in res.json().get("detail", "")

        for good_host in ("127.0.0.1:8765", "127.0.0.1", "localhost:8765", "[::1]:8765"):
            res = client.get("/api/v1/system/health", headers={"Host": good_host})
            assert res.status_code == 200, f"Expected 200 for Host={good_host!r}, got {res.status_code}"


def test_fastapi_output_static_requires_session_token(monkeypatch: pytest.MonkeyPatch) -> None:
    out_dir = get_writable_output_dir() / "aigc"
    out_dir.mkdir(parents=True, exist_ok=True)
    probe_file = out_dir / "_sec_hardening_probe.txt"
    probe_file.write_text("secret-render-artifact", encoding="utf-8")

    token = "ud_test_" + "session_tok_xyz"
    monkeypatch.setenv("UD_SESSION_TOKEN", token)
    try:
        app = create_app()
        with TestClient(app) as client:
            # Missing token -> 401
            r_unauth = client.get("/output/aigc/_sec_hardening_probe.txt")
            assert r_unauth.status_code == 401
            assert "secret-render-artifact" not in r_unauth.text

            # Wrong token -> 401
            r_wrong = client.get("/output/aigc/_sec_hardening_probe.txt", headers={"X-UD-Token": "wrong"})
            assert r_wrong.status_code == 401

            # Valid X-UD-Token -> 200
            r_hdr = client.get("/output/aigc/_sec_hardening_probe.txt", headers={"X-UD-Token": token})
            assert r_hdr.status_code == 200
            assert r_hdr.text == "secret-render-artifact"

            # Valid ?token= -> 200
            r_query = client.get(f"/output/aigc/_sec_hardening_probe.txt?token={token}")
            assert r_query.status_code == 200
            assert r_query.text == "secret-render-artifact"

            # Valid Authorization: Bearer -> 200
            r_bearer = client.get(
                "/output/aigc/_sec_hardening_probe.txt",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert r_bearer.status_code == 200
            assert r_bearer.text == "secret-render-artifact"
    finally:
        probe_file.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# 3. Safe RAG Embedding Cache (Zero Pickle)
# ---------------------------------------------------------------------------


def test_rag_engine_embedding_cache_roundtrip_without_pickle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rag_src = (_REPO_ROOT / "src" / "engines" / "rag_engine.py").read_text(encoding="utf-8")
    assert "import pickle" not in rag_src
    assert "pickle.load" not in rag_src
    assert "pickle.dump" not in rag_src

    sys.modules.setdefault("streamlit", type(sys)("streamlit_mock"))
    from src.engines import rag_engine

    fake_rag_file = tmp_path / "rag_knowledge.json"
    fake_db = {
        "chunk_a": {"source": "控规导则", "content": "容积率上限为 2.0，建筑限高 24 米。"},
        "chunk_b": {"source": "绿地规范", "content": "绿地率不低于 30%，优先布局口袋公园。"},
    }
    fake_rag_file.write_text(json.dumps(fake_db, ensure_ascii=False), encoding="utf-8")

    def _fake_resolve(rel: str) -> Path:
        if rel.endswith("rag_embeddings_cache.npz"):
            return tmp_path / "rag_embeddings_cache.npz"
        if rel.endswith("rag_embeddings_cache.meta.json"):
            return tmp_path / "rag_embeddings_cache.meta.json"
        return fake_rag_file

    monkeypatch.setattr(rag_engine, "load_rag_knowledge", lambda: fake_db)
    monkeypatch.setattr(rag_engine, "load_global_config", lambda: {"data": {"rag_knowledge_path": "rag_knowledge.json"}})
    monkeypatch.setattr(rag_engine, "resolve_path", _fake_resolve)
    monkeypatch.setattr(rag_engine, "load_bge_micro_model", lambda: (None, None))

    # Clear Streamlit/runtime cache wrapper if present
    if hasattr(rag_engine.get_cached_db_embeddings, "clear"):
        rag_engine.get_cached_db_embeddings.clear()

    # First call computes & persists .npz + .meta.json
    emb_first, db_first = rag_engine.get_cached_db_embeddings()
    assert db_first == fake_db
    assert set(emb_first.keys()) == {"chunk_a", "chunk_b"}
    assert (tmp_path / "rag_embeddings_cache.npz").exists()
    assert (tmp_path / "rag_embeddings_cache.meta.json").exists()
    assert not (tmp_path / "rag_embeddings_cache.pkl").exists()

    # Second call (after clearing in-memory cache and blocking embedder) MUST load from .npz cache!
    if hasattr(rag_engine.get_cached_db_embeddings, "clear"):
        rag_engine.get_cached_db_embeddings.clear()

    def _fail_if_recomputed(_texts):
        raise AssertionError("Embedder should not be called on valid .npz cache hit")

    monkeypatch.setattr(rag_engine, "_FAST_DENSE_EMBEDDER", _fail_if_recomputed)
    emb_second, _ = rag_engine.get_cached_db_embeddings()
    assert set(emb_second.keys()) == {"chunk_a", "chunk_b"}
    for k in emb_first:
        np.testing.assert_allclose(emb_second[k], emb_first[k], rtol=1e-6, atol=1e-6)
