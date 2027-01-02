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
    modules = {
        "main.cjs",
        "preload.cjs",
        "hotUpdater.cjs",
        "casUpdater.cjs",
        "urbanDrawAuth.cjs",
        "runtimeManager.cjs",
        "updateVerify.cjs",
    }
    _asar_index(asar, modules)
    with pytest.raises(RuntimeError, match="closeGuard"):
        verify_packaged_electron_shell(asar, ELECTRON_DIR)
    _asar_index(asar, (modules - {"runtimeManager.cjs"}) | {"closeGuard.cjs"})
    with pytest.raises(RuntimeError, match="runtimeManager"):
        verify_packaged_electron_shell(asar, ELECTRON_DIR)
    _asar_index(asar, (modules - {"casUpdater.cjs"}) | {"closeGuard.cjs"})
    with pytest.raises(RuntimeError, match="casUpdater"):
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
    assert manifest["minShellVersion"] == build_hot_bundle.MIN_SHELL_VERSION == "7.4.0"
    assert manifest["bundleVersion"] == "7.4.0-hot.1"
    assert manifest["hotBundleUrl"] == (
        "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/v7.4.0/UltimateDESIGN-HotUpdate-7.4.0-hot.1.zip"
    )
    assert manifest["hotBundleMirrors"] == [
        "https://github.com/Chain813/ultimate-design/releases/download/v7.4.0/UltimateDESIGN-HotUpdate-7.4.0-hot.1.zip"
    ]
    expected_installer = f"UltimateDESIGN-Setup-{build_hot_bundle.APP_VERSION}-x64.exe"
    assert manifest["installerUrl"] == (
        f"https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/v7.4.0/{expected_installer}"
    )
    assert manifest["installerMirrors"] == [
        f"https://github.com/Chain813/ultimate-design/releases/download/v7.4.0/{expected_installer}"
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


def test_sync_release_to_oss_pruning_keeps_latest_and_protects_live_assets():
    from tools.sync_release_to_oss import select_keys_to_prune

    objects = [
        {"key": "gis-data/catalog.json", "size": 100},
        {"key": "releases/hot-update-manifest.json", "size": 894},
        {"key": "releases/runtime/UltimateDESIGN-Runtime-py313-win64-abcdef012345.tar.gz", "size": 380_000_000},
        {"key": "releases/runtime/runtime-manifest-py313-win64-abcdef012345.json", "size": 700},
        {"key": "releases/v7.3.9/UltimateDESIGN-Setup-7.3.9-x64.exe", "size": 580_000_000},
        {"key": "releases/v7.3.9/SHA256SUMS.txt", "size": 200},
        {"key": "releases/v7.4.0/UltimateDESIGN-Setup-7.4.0-x64.exe", "size": 611_000_000},
        {"key": "releases/v7.4.0/UltimateDESIGN-Setup-7.4.0-x64.exe.blockmap", "size": 631_000},
        {"key": "releases/v7.4.0/SHA256SUMS.txt", "size": 213},
        {"key": "releases/v7.4.0/hot-update-manifest.json", "size": 894},
        {"key": "releases/v7.4.0/UltimateDESIGN-HotUpdate-7.4.0-hot.1.zip", "size": 4_000_000},
        {"key": "releases/v7.4.0/UltimateDESIGN-HotUpdate-7.4.0-hot.2.zip", "size": 4_100_000},
        {"key": "releases/v7.4.0/UltimateDESIGN-HotUpdate-7.4.0-hot.3.zip", "size": 4_188_441},
        {"key": "releases/v7.5.0/UltimateDESIGN-Setup-7.5.0-x64.exe", "size": 620_000_000},
        {"key": "releases/v7.5.0/hot-update-manifest.json", "size": 900},
        {"key": "releases/v7.5.0/UltimateDESIGN-HotUpdate-7.5.0-hot.1.zip", "size": 4_200_000},
    ]

    # keep_versions=1 on v7.5.0 -> deletes ALL of v7.3.9 and v7.4.0, keeps root manifest & v7.5.0, never touches gis-data/
    pruned_v750 = [
        item["key"]
        for item in select_keys_to_prune(
            objects=objects,
            prefix="releases",
            current_tag="v7.5.0",
            keep_versions=1,
            active_installer_key="releases/v7.5.0/UltimateDESIGN-Setup-7.5.0-x64.exe",
            active_hot_bundle_key="releases/v7.5.0/UltimateDESIGN-HotUpdate-7.5.0-hot.1.zip",
        )
    ]
    assert "gis-data/catalog.json" not in pruned_v750
    assert "releases/hot-update-manifest.json" not in pruned_v750
    assert "releases/v7.5.0/UltimateDESIGN-Setup-7.5.0-x64.exe" not in pruned_v750
    assert "releases/v7.5.0/UltimateDESIGN-HotUpdate-7.5.0-hot.1.zip" not in pruned_v750
    assert "releases/v7.5.0/hot-update-manifest.json" not in pruned_v750
    assert "releases/v7.4.0/UltimateDESIGN-Setup-7.4.0-x64.exe" in pruned_v750
    assert "releases/v7.3.9/UltimateDESIGN-Setup-7.3.9-x64.exe" in pruned_v750
    assert "releases/runtime/UltimateDESIGN-Runtime-py313-win64-abcdef012345.tar.gz" not in pruned_v750
    assert "releases/runtime/runtime-manifest-py313-win64-abcdef012345.json" not in pruned_v750

    # keep_versions=1 on v7.4.0 -> also prunes superseded hot.1 / hot.2 inside v7.4.0 while keeping active hot.3
    pruned_v740 = [
        item["key"]
        for item in select_keys_to_prune(
            objects=[o for o in objects if not o["key"].startswith("releases/v7.5.0/")],
            prefix="releases",
            current_tag="v7.4.0",
            keep_versions=1,
            active_installer_key="releases/v7.4.0/UltimateDESIGN-Setup-7.4.0-x64.exe",
            active_hot_bundle_key="releases/v7.4.0/UltimateDESIGN-HotUpdate-7.4.0-hot.3.zip",
        )
    ]
    assert pruned_v740 == [
        "releases/v7.3.9/SHA256SUMS.txt",
        "releases/v7.3.9/UltimateDESIGN-Setup-7.3.9-x64.exe",
        "releases/v7.4.0/UltimateDESIGN-HotUpdate-7.4.0-hot.1.zip",
        "releases/v7.4.0/UltimateDESIGN-HotUpdate-7.4.0-hot.2.zip",
    ]


def test_enrich_manifest_stamps_installer_sha256_from_local_and_remote(tmp_path: Path, monkeypatch):
    import hashlib
    import tools.sync_release_to_oss as oss_sync

    exe = tmp_path / "UltimateDESIGN-Setup-7.4.0-x64.exe"
    exe.write_bytes(b"MZ" + b"X" * 2048)
    expected_sha = hashlib.sha256(exe.read_bytes()).hexdigest()

    manifest_file = tmp_path / "hot-update-manifest.json"
    manifest_file.write_text(
        json.dumps(
            {
                "version": "7.4.0",
                "bundleVersion": "7.4.0-hot.4",
                "releaseTag": "v7.4.0",
                "installerUrl": "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/v7.4.0/UltimateDESIGN-Setup-7.4.0-x64.exe",
            }
        ),
        encoding="utf-8",
    )

    out_path = tmp_path / "out" / "hot-update-manifest.json"
    enriched, _raw = oss_sync.enrich_manifest_with_installer_metadata(
        manifest_file,
        binaries=[exe],
        tag="v7.4.0",
        write_enriched_path=out_path,
    )
    assert enriched["installerSha256"] == expected_sha
    assert enriched["installerBytes"] == 2050
    assert json.loads(out_path.read_text(encoding="utf-8"))["installerSha256"] == expected_sha

    # Hot-only fallback: no local .exe -> falls back to remote OSS HEAD x-oss-meta-sha256
    monkeypatch.setattr(
        oss_sync,
        "head_remote_object",
        lambda key, **_kw: {"size": 611_633_882, "sha256": "b" * 64, "etag": "e"}
        if key == "releases/v7.4.0/UltimateDESIGN-Setup-7.4.0-x64.exe"
        else None,
    )
    enriched_remote, _raw2 = oss_sync.enrich_manifest_with_installer_metadata(
        manifest_file,
        binaries=[],
        tag="v7.4.0",
    )
    assert enriched_remote["installerSha256"] == "b" * 64
    assert enriched_remote["installerBytes"] == 611_633_882

    # Hot-only fallback for CAS releases: no per-tag NSIS .exe -> falls back to root UltimateDESIGN-Installer.exe
    monkeypatch.setattr(
        oss_sync,
        "head_remote_object",
        lambda key, **_kw: {"size": 523_264, "sha256": "c" * 64, "etag": "e2"}
        if key == "releases/UltimateDESIGN-Installer.exe"
        else None,
    )
    enriched_cas, _raw3 = oss_sync.enrich_manifest_with_installer_metadata(
        manifest_file,
        binaries=[],
        tag="v7.4.1",
    )
    assert enriched_cas["installerUrl"] == "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/UltimateDESIGN-Installer.exe"
    assert enriched_cas["installerMirrors"] == [
        "https://github.com/Chain813/ultimate-design/releases/download/v7.4.1/UltimateDESIGN-Installer.exe"
    ]
    assert enriched_cas["installerSha256"] == "c" * 64
    assert enriched_cas["installerBytes"] == 523_264


def test_nsis_packaging_direct_extract_and_upgrade_in_place_config():
    pkg = json.loads((REPO_ROOT / "desktop" / "electron" / "package.json").read_text(encoding="utf-8"))
    nsis = pkg["build"]["nsis"]
    assert nsis["oneClick"] is False
    assert nsis["allowToChangeInstallationDirectory"] is True
    assert nsis["differentialPackage"] is False
    assert nsis["useZip"] is True
    assert nsis["include"] == "build/installer.nsh"

    nsh_path = REPO_ROOT / "desktop" / "electron" / "build" / "installer.nsh"
    assert nsh_path.exists()
    nsh = nsh_path.read_text(encoding="utf-8")
    assert "!macro _isUpdatedOrExisting" in nsh
    assert "!macro customInstallMode" in nsh
    assert "!macro customRemoveFiles" in nsh
    assert "!macro customInstall" in nsh
    assert "!pragma warning disable 6010" in nsh
    assert "APP_INSTALLER_STORE_FILE" in nsh
    assert ".ud-runtime-preserve" in nsh
    assert "runtimeManager.cjs" in pkg["build"]["files"]
    assert "casUpdater.cjs" in pkg["build"]["files"]


def test_runtime_pack_id_determinism_and_manifest_generation(tmp_path: Path):
    from tools.runtime_pack import build_runtime_pack, compute_runtime_id

    rid1 = compute_runtime_id(REPO_ROOT)
    rid2 = compute_runtime_id(REPO_ROOT)
    assert rid1 == rid2
    assert rid1.startswith("py313-desktop-win64-")
    assert len(rid1.split("-")[-1]) == 12

    fake_rt = tmp_path / "rt"
    (fake_rt / "python").mkdir(parents=True)
    (fake_rt / "python" / "python.exe").write_bytes(b"MZ" + b"0" * 128)
    (fake_rt / "duckdb_extensions").mkdir(parents=True)
    (fake_rt / "duckdb_extensions" / "spatial.duckdb_extension").write_bytes(b"EXT")

    out_dir = tmp_path / "out"
    archive_path, manifest_path, manifest = build_runtime_pack(
        runtime_dir=fake_rt,
        out_dir=out_dir,
        runtime_id=rid1,
    )
    assert archive_path.is_file()
    assert manifest_path.is_file()
    assert manifest["runtimeId"] == rid1
    assert len(manifest["sha256"]) == 64
    assert manifest["bytes"] == archive_path.stat().st_size
    assert manifest["downloadUrl"].startswith("https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/runtime/")
    assert manifest["mirrors"][0].startswith("https://github.com/Chain813/ultimate-design/releases/download/runtime-")

