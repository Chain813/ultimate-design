"""Tests for 5-layer Zstd-19 CAS packager, desktop-slimmed runtime pack, and reference-counted OSS GC."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess

from tools.cas_pack import (
    LAYER_ORDER,
    build_cas_release,
    partition_unpacked_dir,
    select_unreferenced_cas_keys,
)
from tools.runtime_pack import (
    DESKTOP_RUNTIME_EXCLUDE_DIRS,
    build_runtime_pack,
    compute_runtime_id,
)
from tools.sync_release_to_oss import select_keys_to_prune


def _seed_fake_unpacked(root: Path) -> None:
    files = {
        "UltimateDESIGN.exe": b"MZ-ELECTRON" * 64,
        "chrome_100_percent.pak": b"PAK" * 128,
        "locales/zh-CN.pak": b"ZH" * 64,
        "resources/app.asar": b"ASAR" * 256,
        "resources/runtime/runtime-manifest.json": b'{"runtimeId":"py313-desktop-win64-111111111111"}',
        "resources/launcher/UltimateDESIGN.exe": b"MZ-LAUNCHER" * 32,
        "resources/launcher/icon.ico": b"ICO" * 16,
        "resources/workspace/desktop/backend/main.py": b"app = True\n",
        "resources/workspace/src/__version__.py": b'__version__ = "7.4.0"\n',
        "resources/workspace/native/ud_fast_gateway/bin/ud-gateway.exe": b"MZ-GW" * 32,
        "resources/workspace/native/rs_building_kernel/bin/rs_building_kernel.dll": b"MZ-DLL" * 32,
        "resources/workspace/data/gis/Boundary_Scope.geojson": b'{"type":"FeatureCollection","features":[]}',
        "resources/workspace/static/water.geojson": b'{"type":"FeatureCollection","features":[]}',
    }
    for rel, data in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)


def test_desktop_runtime_excludes_legacy_streamlit_but_keeps_markitdown_and_fitz():
    excluded = set(DESKTOP_RUNTIME_EXCLUDE_DIRS)
    assert {"streamlit", "plotly", "pydeck", "folium", "pytest", "ruff"}.issubset(excluded)
    # Critical backend dependencies must NEVER be excluded
    for required in ("markitdown", "magika", "onnxruntime", "fitz", "pymupdf", "jieba", "sklearn", "duckdb"):
        assert required not in excluded


def test_cas_four_layer_partition_build_and_rust_extraction(tmp_path: Path):
    unpacked = tmp_path / "win-unpacked"
    _seed_fake_unpacked(unpacked)

    buckets = partition_unpacked_dir(unpacked)
    assert set(buckets.keys()) == set(LAYER_ORDER)
    assert "UltimateDESIGN.exe" in buckets["electron"]
    assert "resources/workspace/data/gis/Boundary_Scope.geojson" in buckets["demo-data"]
    assert "resources/workspace/native/ud_fast_gateway/bin/ud-gateway.exe" in buckets["native"]
    assert "resources/launcher/UltimateDESIGN.exe" in buckets["native"]
    assert "resources/app.asar" in buckets["app"]

    fake_rt = tmp_path / "rt"
    (fake_rt / "python").mkdir(parents=True)
    (fake_rt / "python" / "python.exe").write_bytes(b"MZ-PY" * 64)
    (fake_rt / "duckdb_extensions").mkdir(parents=True)
    (fake_rt / "duckdb_extensions" / "spatial.duckdb_extension").write_bytes(b"DUCK" * 32)

    rid = compute_runtime_id()
    assert rid.startswith("py313-desktop-win64-")
    rt_arch, _rt_mpath, rt_manifest = build_runtime_pack(
        runtime_dir=fake_rt,
        out_dir=tmp_path / "rt-out",
        runtime_id=rid,
        zstd_level=3,
    )
    assert rt_arch.name.endswith(".tar.zst")
    assert rt_manifest["unpackedBytes"] > 0

    fake_inst = tmp_path / "ud-installer.exe"
    fake_inst.write_bytes(b"MZ-INSTALLER" * 64)

    channel_path, channel, archives = build_cas_release(
        unpacked_dir=unpacked,
        out_dir=tmp_path / "cas-out",
        version="7.4.0",
        release_tag="v7.4.0",
        runtime_manifest=rt_manifest,
        installer_exe=fake_inst,
        zstd_level=3,
    )
    assert channel_path.is_file()
    assert len(archives) == 4
    assert [l["id"] for l in channel["layers"]] == list(LAYER_ORDER)
    assert channel["installer"]["name"] == "UltimateDESIGN-Installer.exe"
    assert len(channel["installer"]["sha256"]) == 64

    # Verify our compiled Windows Rust `ud-launcher.exe --extract-tar-zst` can extract all 4 CAS layers cleanly!
    launcher_bin = Path("native/ud_launcher/bin/ud-launcher.exe").resolve()
    if os.name == "nt" and launcher_bin.is_file():
        extracted_slot = tmp_path / "中文槽位" / "app-7.4.0"
        for arch in archives:
            res = subprocess.run(
                [str(launcher_bin), "--extract-tar-zst", str(arch), str(extracted_slot)],
                capture_output=True,
                text=True,
                check=False,
            )
            assert res.returncode == 0, res.stderr
        assert (extracted_slot / "UltimateDESIGN.exe").is_file()
        assert (extracted_slot / "resources" / "slot-manifest.json").is_file()
        sm = json.loads((extracted_slot / "resources" / "slot-manifest.json").read_text(encoding="utf-8"))
        assert set(sm["layers"].keys()) == set(LAYER_ORDER)


def test_cas_reference_counted_gc_never_drops_active_layers_even_over_1gb():
    objects = [
        {"key": "releases/cas/channel-stable.json", "size": 1500},
        {"key": "releases/cas/layers/ud-layer-electron-aaa.tar.zst", "size": 900_000_000},
        {"key": "releases/cas/layers/ud-layer-app-active.tar.zst", "size": 600_000_000},
        {"key": "releases/cas/layers/ud-layer-app-old.tar.zst", "size": 5_000_000},
        {"key": "releases/runtime/UltimateDESIGN-Runtime-active.tar.zst", "size": 260_000_000},
    ]
    refs = {
        "releases/cas/layers/ud-layer-electron-aaa.tar.zst",
        "releases/cas/layers/ud-layer-app-active.tar.zst",
        "releases/runtime/UltimateDESIGN-Runtime-active.tar.zst",
    }
    # Active layers total 1.76 GB (> 1 GB): MUST NOT be discarded; only unreferenced old app layer is pruned
    pruned = select_unreferenced_cas_keys(objects=objects, prefix="releases", referenced_keys=refs)
    assert [x["key"] for x in pruned] == ["releases/cas/layers/ud-layer-app-old.tar.zst"]

    # Legacy sync_release_to_oss pruning must ALSO never touch `releases/cas/*` or `releases/UltimateDESIGN-Installer.exe`
    legacy_pruned = select_keys_to_prune(
        objects=[
            *objects,
            {"key": "releases/UltimateDESIGN-Installer.exe", "size": 420_000},
            {"key": "releases/v7.4.0/UltimateDESIGN-HotUpdate-7.4.0-hot.6.zip", "size": 4_000_000},
        ],
        prefix="releases",
        current_tag="v7.4.0",
        keep_versions=1,
        active_installer_key="releases/UltimateDESIGN-Installer.exe",
        active_hot_bundle_key="releases/v7.4.0/UltimateDESIGN-HotUpdate-7.4.0-hot.6.zip",
    )
    assert legacy_pruned == []
