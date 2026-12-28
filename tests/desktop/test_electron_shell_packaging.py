import json
from pathlib import Path
import struct
import sys
import zipfile

import pytest

from tools import build_hot_bundle
from tools.build_desktop_release import (
    ELECTRON_DIR,
    REPO_ROOT,
    verify_packaged_electron_shell,
    verify_staged_runtime_dependencies,
)


def _asar_index(path, filenames):
    files = {}
    chunks = []
    off = 0
    for name in filenames:
        content = (ELECTRON_DIR / name).read_bytes()
        files[name] = {"size": len(content), "offset": str(off)}
        chunks.append(content)
        off += len(content)
    body = json.dumps({"files": files}).encode()
    payload = (len(body) + 4 + 3) & ~3
    padding = bytes(payload - len(body) - 4)
    path.write_bytes(struct.pack("<IIII", 4, payload + 4, payload, len(body)) + body + padding + b"".join(chunks))


def test_shell_module_closure_requires_close_guard(tmp_path: Path):
    asar = tmp_path / "app.asar"
    modules = {"main.cjs", "preload.cjs", "hotUpdater.cjs", "urbanDrawAuth.cjs"}
    _asar_index(asar, modules)
    with pytest.raises(RuntimeError, match="closeGuard"):
        verify_packaged_electron_shell(asar, ELECTRON_DIR)
    _asar_index(asar, modules | {"closeGuard.cjs"})
    verify_packaged_electron_shell(asar, ELECTRON_DIR)
    raw = asar.read_bytes()
    asar.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
    with pytest.raises(RuntimeError, match="not the built source"):
        verify_packaged_electron_shell(asar, ELECTRON_DIR)


def test_actual_builder_manifest_lists_close_guard():
    manifest = json.loads((ELECTRON_DIR / "package.json").read_text(encoding="utf-8"))
    assert "closeGuard.cjs" in manifest["build"]["files"]


def test_verify_staged_runtime_dependencies_passes_current_venv_and_catches_missing_pkg():
    verify_staged_runtime_dependencies(Path(sys.executable), REPO_ROOT)
    with pytest.raises(RuntimeError, match="missing required L0-L6 packages"):
        verify_staged_runtime_dependencies(
            Path(sys.executable),
            REPO_ROOT,
            required_imports=("duckdb", "_nonexistent_l6_sentinel_pkg_xyz"),
        )


def test_build_hot_bundle_includes_dcc_bridges_and_l6_cognition(tmp_path: Path, monkeypatch):
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir(parents=True, exist_ok=True)
    (dist_dir / "index.html").write_text("<html></html>", encoding="utf-8")
    monkeypatch.setattr(build_hot_bundle, "FRONTEND_DIST", dist_dir)

    out_dir = tmp_path / "hot-out"
    zip_path, manifest_path = build_hot_bundle.build_hot_bundle(
        bundle_version="7.4.0-hot.1",
        min_shell_version="7.4.0",
        release_tag="v7.4.0",
        repo_slug="Chain813/ultimate-design",
        include_intro=False,
        notes="preflight",
        out_dir=out_dir,
    )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["minShellVersion"] == "7.4.0"
    assert manifest["bundleVersion"] == "7.4.0-hot.1"
    assert manifest["hotBundleUrl"] == (
        "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/v7.4.0/UltimateDESIGN-HotUpdate-7.4.0-hot.1.zip"
    )
    assert manifest["hotBundleMirrors"] == [
        "https://github.com/Chain813/ultimate-design/releases/download/v7.4.0/UltimateDESIGN-HotUpdate-7.4.0-hot.1.zip"
    ]
    assert manifest["installerUrl"] == (
        "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/v7.4.0/UltimateDESIGN-Setup-7.4.0-x64.exe"
    )
    assert manifest["installerMirrors"] == [
        "https://github.com/Chain813/ultimate-design/releases/download/v7.4.0/UltimateDESIGN-Setup-7.4.0-x64.exe"
    ]
    with zipfile.ZipFile(zip_path, "r") as zf:
        names = set(zf.namelist())
    assert "workspace-patch/tools/dcc_bridges/sketchup_bridge/ud_sketchup_bridge.rb" in names
    assert "workspace-patch/tools/dcc_bridges/blender_addon/ud_blender_bridge.py" in names
    assert "workspace-patch/desktop/backend/harness_cognition/benchmark.py" in names
    assert "workspace-patch/desktop/backend/harness_planning/local_packs/cn_northeast_severe_cold.yaml" in names
    assert "workspace-patch/desktop/backend/harness_planning/local_packs/jp_bsa_slant_shadow.yaml" in names
    assert sum(1 for n in names if n.startswith("workspace-patch/desktop/backend/harness_planning/local_packs/") and n.endswith(".yaml")) == 12


def test_sync_release_to_oss_discovery_ordering_and_signing(tmp_path: Path):
    from tools import sync_release_to_oss as oss_sync

    sub_a = tmp_path / "inst"
    sub_b = tmp_path / "hot"
    sub_a.mkdir()
    sub_b.mkdir()
    (sub_a / "UltimateDESIGN-Setup-7.4.0-x64.exe").write_bytes(b"exe")
    (sub_a / "UltimateDESIGN-Setup-7.4.0-x64.exe.blockmap").write_bytes(b"bm")
    (sub_a / "SHA256SUMS.txt").write_text("abc  UltimateDESIGN-Setup-7.4.0-x64.exe\n", encoding="utf-8")
    (sub_b / "UltimateDESIGN-HotUpdate-7.4.0-hot.3.zip").write_bytes(b"zip")
    (sub_b / "hot-update-manifest.json").write_text('{"version":"7.4.0"}', encoding="utf-8")
    (sub_b / "unrelated.tmp").write_text("ignore", encoding="utf-8")

    binaries, manifest = oss_sync.discover_release_files(tmp_path)
    assert [p.name for p in binaries] == [
        "UltimateDESIGN-Setup-7.4.0-x64.exe",
        "UltimateDESIGN-Setup-7.4.0-x64.exe.blockmap",
        "UltimateDESIGN-HotUpdate-7.4.0-hot.3.zip",
        "SHA256SUMS.txt",
    ]
    assert manifest is not None and manifest.name == "hot-update-manifest.json"
    assert oss_sync.cache_control_for_name("hot-update-manifest.json") == "no-cache, max-age=60"
    assert "immutable" in oss_sync.cache_control_for_name("UltimateDESIGN-Setup-7.4.0-x64.exe")

    headers = oss_sync.build_oss_auth_headers(
        "PUT",
        "releases/v7.4.0/hot-update-manifest.json",
        "TEST_AK",
        "TEST_SK",
        content_type="application/json; charset=utf-8",
        oss_headers={"x-oss-meta-sha256": "deadbeef"},
        date_str="Mon, 28 Dec 2026 12:00:00 GMT",
    )
    assert headers["Authorization"].startswith("OSS TEST_AK:")
    assert headers["x-oss-meta-sha256"] == "deadbeef"
