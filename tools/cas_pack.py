#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build and publish 5-layer Zstd-19 Content-Addressed Storage (CAS) releases for UltimateDESIGN.

Partitions `release/win-unpacked/` into 4 disjoint, deterministic `.tar.zst` shell layers:
  1. `electron`   (~85 MB)  — Electron/Chromium runtime & locales (changes rarely)
  2. `demo-data`  (~16 MB)  — Changchun demonstration GIS, GeoParquet cache, RAG & static assets
  3. `native`     (~0.7 MB) — Rust building kernel DLL, Rust Fast-Boot gateway & permanent stub launcher
  4. `app`        (~5 MB)   — React frontend (`app.asar`), backend/src/tools/docs & `slot-manifest.json`
Combined with Layer 5 (`runtime` from `tools/runtime_pack.py`), both the ~415 KB native Win32 online
installer (`UltimateDESIGN-Installer.exe`) and Electron's background A/B updater (`casUpdater.cjs`)
consume the exact same zero-duplication `.tar.zst` layers hosted on Aliyun Beijing OSS (with GitHub
Releases fallback).

OSS GC guarantees:
  - Strictly reference-counted (`keep_versions = 1`): NEVER discards any layer or runtime archive
    referenced by the active `channel-stable.json` regardless of total size (even > 1 GB / > 2 GB).
  - Deletes ONLY unreferenced obsolete layer archives after every new asset passes HTTP 200 HEAD check.
  - Emits a non-blocking storage waterline report against the 40 GB Aliyun OSS storage pack.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.runtime_pack import (  # noqa: E402
    DEFAULT_REPO_SLUG,
    create_tar_zst_archive,
)
from tools.sign_manifest import DEFAULT_KEY_ENV, sign_manifest_file, verify_manifest_file  # noqa: E402
from tools.sync_release_to_oss import (  # noqa: E402
    DEFAULT_OSS_BUCKET,
    DEFAULT_OSS_ENDPOINT,
    DEFAULT_OSS_PREFIX,
    MULTIPART_THRESHOLD_BYTES,
    delete_oss_object,
    head_remote_object,
    list_oss_objects,
    oss_public_url,
    put_multipart_file,
    put_small_file,
    sha256_file,
)

CAS_SCHEMA_VERSION = 1
LAYER_ORDER: tuple[str, ...] = ("electron", "demo-data", "native", "app")
OSS_PACK_QUOTA_BYTES = 40 * 1024 * 1024 * 1024  # 40 GB standard storage pack (informational only)


def classify_unpacked_relpath(rel_posix: str) -> str:
    """Assign each relative POSIX file path inside `win-unpacked/` to exactly one shell layer."""
    p = rel_posix.lstrip("/")
    if p.startswith("resources/workspace/native/") or p.startswith("resources/launcher/"):
        return "native"
    if p.startswith("resources/workspace/data/") or p.startswith("resources/workspace/static/"):
        return "demo-data"
    if (
        p == "resources/app.asar"
        or p.startswith("resources/app.asar.unpacked/")
        or p.startswith("resources/runtime/")
        or p.startswith("resources/workspace/")
        or p == "resources/slot-manifest.json"
    ):
        return "app"
    return "electron"


def partition_unpacked_dir(unpacked_dir: Path) -> dict[str, list[str]]:
    """Return disjoint sorted relative POSIX file paths for each of the 4 shell layers."""
    buckets: dict[str, list[str]] = {lid: [] for lid in LAYER_ORDER}
    all_files: list[str] = []
    for f in sorted(unpacked_dir.rglob("*")):
        if not f.is_file():
            continue
        rel = f.relative_to(unpacked_dir).as_posix()
        if rel == "resources/slot-manifest.json":
            continue
        all_files.append(rel)
        buckets[classify_unpacked_relpath(rel)].append(rel)

    union_count = sum(len(v) for v in buckets.values())
    if union_count != len(all_files):
        raise RuntimeError(f"Layer partition mismatch: {union_count} != {len(all_files)}")
    return buckets


def _hash_layer_inventory(unpacked_dir: Path, rel_paths: list[str]) -> tuple[str, list[dict[str, Any]], int]:
    """Compute deterministic 16-hex layer hash + file inventory + total unpacked bytes."""
    h = hashlib.sha256()
    records: list[dict[str, Any]] = []
    total_bytes = 0
    for rel in sorted(rel_paths):
        fp = unpacked_dir / rel
        sz = fp.stat().st_size
        fsha = sha256_file(fp)
        total_bytes += sz
        h.update(f"{rel}\0{fsha}\0{sz}\n".encode("utf-8"))
        records.append({"path": rel, "sha256": fsha, "bytes": sz})
    return h.hexdigest()[:16], records, total_bytes


def _copy_layer_to_stage(src_root: Path, rel_paths: list[str], stage_root: Path) -> list[str]:
    top_entries: set[str] = set()
    for rel in rel_paths:
        dst = stage_root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_root / rel, dst)
        top_entries.add(rel.split("/", 1)[0])
    return sorted(top_entries)


def build_cas_release(
    *,
    unpacked_dir: Path,
    out_dir: Path,
    version: str,
    release_tag: str,
    runtime_manifest: dict[str, Any],
    installer_exe: Path | None = None,
    notes: str = "",
    repo_slug: str = DEFAULT_REPO_SLUG,
    bucket: str = DEFAULT_OSS_BUCKET,
    endpoint: str = DEFAULT_OSS_ENDPOINT,
    prefix: str = DEFAULT_OSS_PREFIX,
    zstd_level: int = 19,
    reuse_live_layers: bool = False,
) -> tuple[Path, dict[str, Any], list[Path]]:
    """Pack `unpacked_dir` into 4 Zstd-19 content-addressed layers + `channel-stable.json`."""
    unpacked_dir = unpacked_dir.resolve()
    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    layers_out = out_dir / "layers"
    layers_out.mkdir(parents=True, exist_ok=True)

    buckets = partition_unpacked_dir(unpacked_dir)
    clean_prefix = prefix.strip().strip("/")
    clean_tag = release_tag.strip().strip("/")
    built_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")

    # Compute exact file inventories for the 3 non-app layers first so `slot-manifest.json`
    # embedded inside `layer-app` carries exact per-layer hashes & file lists for NTFS hardlinking!
    layer_meta: dict[str, tuple[str, list[dict[str, Any]], int]] = {}
    for lid in ("electron", "demo-data", "native"):
        layer_meta[lid] = _hash_layer_inventory(unpacked_dir, buckets[lid])
    # Compute app inventory before adding slot-manifest.json
    app_hash_pre, app_files_pre, _app_bytes_pre = _hash_layer_inventory(unpacked_dir, buckets["app"])
    layer_meta["app"] = (app_hash_pre, app_files_pre, _app_bytes_pre)

    slot_manifest = {
        "schemaVersion": CAS_SCHEMA_VERSION,
        "version": version,
        "releaseTag": clean_tag,
        "runtimeId": str(runtime_manifest.get("runtimeId") or ""),
        "builtAt": built_at,
        "layers": {
            lid: {
                "layerHash": layer_meta[lid][0],
                "fileCount": len(layer_meta[lid][1]),
                "unpackedBytes": layer_meta[lid][2],
                "files": layer_meta[lid][1],
            }
            for lid in LAYER_ORDER
        },
    }
    slot_manifest_path = unpacked_dir / "resources" / "slot-manifest.json"
    slot_manifest_path.parent.mkdir(parents=True, exist_ok=True)
    slot_manifest_path.write_text(json.dumps(slot_manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Include `resources/slot-manifest.json` inside `app` layer and recompute final `app` layer hash
    buckets["app"] = sorted([*buckets["app"], "resources/slot-manifest.json"])
    layer_meta["app"] = _hash_layer_inventory(unpacked_dir, buckets["app"])

    built_archives: list[Path] = []
    manifest_layers: list[dict[str, Any]] = []
    for lid in LAYER_ORDER:
        rel_paths = buckets[lid]
        if not rel_paths:
            continue
        lhash, _records, unpacked_bytes = layer_meta[lid]
        archive_name = f"ud-layer-{lid}-{lhash}.tar.zst"
        archive_path = layers_out / archive_name
        oss_key = f"{clean_prefix}/cas/layers/{archive_name}"
        oss_url = oss_public_url(oss_key, bucket=bucket, endpoint=endpoint)
        gh_url = f"https://github.com/{repo_slug}/releases/download/{clean_tag}/{archive_name}"

        reused_head = None
        if reuse_live_layers:
            oss_head = head_remote_object(oss_key, bucket=bucket, endpoint=endpoint)
            if oss_head and oss_head.get("size", 0) > 0 and len(oss_head.get("sha256", "")) == 64:
                try:
                    import requests

                    gh_sess = requests.Session()
                    gh_sess.trust_env = True
                    gh_r = gh_sess.head(gh_url, timeout=(8, 12), allow_redirects=True)
                    gh_cl = gh_r.headers.get("Content-Length", "")
                    if gh_r.status_code == 200 and gh_cl.isdigit() and int(gh_cl) == int(oss_head["size"]):
                        reused_head = oss_head
                except Exception:
                    reused_head = None
        if reused_head and reused_head.get("size", 0) > 0 and len(reused_head.get("sha256", "")) == 64:
            arch_sha = reused_head["sha256"]
            arch_bytes = int(reused_head["size"])
            print(
                f"[CAS] REUSE live unchanged layer={lid}: {archive_name} "
                f"({arch_bytes / 1024 / 1024:.2f} MB, 0s recompression)",
                flush=True,
            )
        else:
            tmp_stage = Path(tempfile.mkdtemp(prefix=f"ud-cas-{lid}-"))
            try:
                top_members = _copy_layer_to_stage(unpacked_dir, rel_paths, tmp_stage)
                print(
                    f"[CAS] Packing layer={lid} ({len(rel_paths)} files, "
                    f"{unpacked_bytes / 1024 / 1024:.1f} MB unpacked) -> {archive_name}",
                    flush=True,
                )
                create_tar_zst_archive(tmp_stage, top_members, archive_path, zstd_level=zstd_level)
            finally:
                shutil.rmtree(tmp_stage, ignore_errors=True)

            arch_sha = sha256_file(archive_path)
            arch_bytes = archive_path.stat().st_size
            built_archives.append(archive_path)
            print(
                f"[CAS]   -> {archive_name}: {arch_bytes / 1024 / 1024:.2f} MB "
                f"({arch_bytes * 100.0 / max(1, unpacked_bytes):.1f}% ratio)",
                flush=True,
            )
        manifest_layers.append(
            {
                "id": lid,
                "layerHash": lhash,
                "archiveName": archive_name,
                "url": oss_url,
                "mirrors": [gh_url],
                "sha256": arch_sha,
                "bytes": arch_bytes,
                "unpackedBytes": unpacked_bytes,
                "fileCount": len(rel_paths),
            }
        )

    installer_obj: dict[str, Any] = {}
    if installer_exe is not None and installer_exe.is_file():
        inst_name = "UltimateDESIGN-Installer.exe"
        inst_dst = out_dir / inst_name
        if installer_exe.resolve() != inst_dst.resolve():
            shutil.copy2(installer_exe, inst_dst)
        inst_sha = sha256_file(inst_dst)
        inst_bytes = inst_dst.stat().st_size
        installer_obj = {
            "name": inst_name,
            "url": oss_public_url(f"{clean_prefix}/{inst_name}", bucket=bucket, endpoint=endpoint),
            "mirrors": [f"https://github.com/{repo_slug}/releases/download/{clean_tag}/{inst_name}"],
            "sha256": inst_sha,
            "bytes": inst_bytes,
        }

    rt_url = str(runtime_manifest.get("url") or runtime_manifest.get("downloadUrl") or "")
    channel: dict[str, Any] = {
        "schemaVersion": CAS_SCHEMA_VERSION,
        "version": version,
        "releaseTag": clean_tag,
        "publishedAt": built_at,
        "notes": notes or f"UltimateDESIGN {version} (5-layer Zstd-19 CAS + A/B atomic dual-slot)",
        "installer": installer_obj,
        "runtime": {
            "runtimeId": str(runtime_manifest["runtimeId"]),
            "archiveName": str(runtime_manifest["archiveName"]),
            "archiveFormat": str(runtime_manifest.get("archiveFormat") or "tar.zst"),
            "url": rt_url,
            "mirrors": list(runtime_manifest.get("mirrors") or []),
            "sha256": str(runtime_manifest["sha256"]),
            "bytes": int(runtime_manifest["bytes"]),
            "unpackedBytes": int(runtime_manifest.get("unpackedBytes") or int(runtime_manifest["bytes"]) * 3),
        },
        "layers": manifest_layers,
    }

    channel_path = out_dir / "channel-stable.json"
    channel_path.write_text(json.dumps(channel, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if os.environ.get(DEFAULT_KEY_ENV, "").strip():
        sig_path = sign_manifest_file(channel_path, key_env=DEFAULT_KEY_ENV)
        print(f"[CAS] Signed channel-stable.json -> {sig_path}", flush=True)

    total_dl = channel["runtime"]["bytes"] + sum(l["bytes"] for l in manifest_layers)
    print(
        f"[CAS] Built channel-stable.json (v{version}): 4 shell layers = "
        f"{sum(l['bytes'] for l in manifest_layers) / 1024 / 1024:.2f} MB, "
        f"total first-install with runtime = {total_dl / 1024 / 1024:.2f} MB",
        flush=True,
    )
    return channel_path, channel, built_archives


def select_unreferenced_cas_keys(
    *,
    objects: list[dict[str, Any]],
    prefix: str,
    referenced_keys: set[str],
) -> list[dict[str, Any]]:
    """Select ONLY obsolete unreferenced `.tar.zst` layer archives under `<prefix>/cas/layers/`.
    NEVER deletes any active referenced layer regardless of total storage size.
    """
    clean_prefix = prefix.strip().strip("/")
    layers_prefix = f"{clean_prefix}/cas/layers/"
    norm_refs = {k.lstrip("/") for k in referenced_keys}
    to_delete: list[dict[str, Any]] = []
    for obj in objects:
        key = str(obj.get("key") or "").lstrip("/")
        if not key.startswith(layers_prefix) or key.endswith("/"):
            continue
        if key in norm_refs:
            continue
        to_delete.append({"key": key, "size": int(obj.get("size") or 0)})
    return sorted(to_delete, key=lambda x: x["key"])


def sync_cas_release_to_oss(
    *,
    cas_dir: Path,
    channel_path: Path,
    ak_id: str,
    ak_secret: str,
    bucket: str = DEFAULT_OSS_BUCKET,
    endpoint: str = DEFAULT_OSS_ENDPOINT,
    prefix: str = DEFAULT_OSS_PREFIX,
    workers: int = 12,
    prune_unreferenced: bool = True,
    use_env_proxy: bool = False,
) -> dict[str, Any]:
    """Incrementally upload ONLY changed `.tar.zst` layers + `UltimateDESIGN-Installer.exe`,
    HEAD-verify every referenced object, atomically publish `channel-stable.json`, and run
    reference-counted GC with storage waterline telemetry."""
    if not ak_id or not ak_secret:
        raise RuntimeError("Missing OSS_ACCESS_KEY_ID / OSS_ACCESS_KEY_SECRET")

    channel = json.loads(channel_path.read_text(encoding="utf-8"))
    clean_prefix = prefix.strip().strip("/")
    clean_tag = str(channel["releaseTag"]).strip().strip("/")
    uploaded: list[str] = []
    skipped: list[str] = []
    referenced_keys: set[str] = set()

    def _upload_if_needed(local_path: Path, obj_key: str) -> None:
        local_size = local_path.stat().st_size
        local_sha = sha256_file(local_path)
        existing = head_remote_object(obj_key, bucket=bucket, endpoint=endpoint, use_env_proxy=use_env_proxy)
        if existing and existing["size"] == local_size and (not existing["sha256"] or existing["sha256"] == local_sha):
            print(f"[CAS-OSS] SKIP (unchanged): {obj_key} ({local_size / 1024 / 1024:.2f} MB)", flush=True)
            skipped.append(obj_key)
            return
        print(f"[CAS-OSS] UPLOAD: {local_path.name} -> {obj_key} ({local_size / 1024 / 1024:.2f} MB)", flush=True)
        if local_size >= MULTIPART_THRESHOLD_BYTES:
            put_multipart_file(
                local_path,
                obj_key,
                ak_id=ak_id,
                ak_secret=ak_secret,
                bucket=bucket,
                endpoint=endpoint,
                file_sha256=local_sha,
                workers=workers,
                use_env_proxy=use_env_proxy,
            )
        else:
            put_small_file(
                local_path,
                obj_key,
                ak_id=ak_id,
                ak_secret=ak_secret,
                bucket=bucket,
                endpoint=endpoint,
                file_sha256=local_sha,
                use_env_proxy=use_env_proxy,
            )
        verify = head_remote_object(obj_key, bucket=bucket, endpoint=endpoint, use_env_proxy=use_env_proxy)
        if not verify or verify["size"] != local_size:
            raise RuntimeError(f"Post-upload HEAD verification failed for {obj_key}: {verify}")
        uploaded.append(obj_key)

    # 1. Upload changed shell layers first (skip layers reused remotely via --reuse-live-layers)
    layers_dir = cas_dir / "layers"
    for layer in channel.get("layers", []):
        aname = layer["archiveName"]
        obj_key = f"{clean_prefix}/cas/layers/{aname}"
        referenced_keys.add(obj_key)
        local_arch = layers_dir / aname
        if not local_arch.is_file():
            existing = head_remote_object(obj_key, bucket=bucket, endpoint=endpoint, use_env_proxy=use_env_proxy)
            if existing and existing["size"] == int(layer["bytes"]):
                print(f"[CAS-OSS] VERIFIED LIVE (reused remotely): {obj_key}", flush=True)
                skipped.append(obj_key)
                continue
            raise FileNotFoundError(f"Missing local layer archive and not live on OSS: {local_arch}")
        _upload_if_needed(local_arch, obj_key)

    # 2. Verify live runtime pack on OSS BEFORE publishing channel-stable.json
    rt_url = str(channel["runtime"]["url"])
    expected_host = f"https://{bucket}.{endpoint}/"
    if rt_url.startswith(expected_host):
        rt_key = rt_url[len(expected_host):].split("?", 1)[0].lstrip("/")
        rt_head = head_remote_object(rt_key, bucket=bucket, endpoint=endpoint, use_env_proxy=use_env_proxy)
        if not rt_head or rt_head["size"] != int(channel["runtime"]["bytes"]):
            raise RuntimeError(f"Referenced runtime pack not verified live on OSS: {rt_key} ({rt_head})")
        referenced_keys.add(rt_key)

    # 3. Upload native Rust online installer (`releases/UltimateDESIGN-Installer.exe`)
    inst_info = channel.get("installer") or {}
    if inst_info.get("name"):
        inst_local = cas_dir / inst_info["name"]
        if inst_local.is_file():
            inst_key = f"{clean_prefix}/{inst_info['name']}"
            referenced_keys.add(inst_key)
            _upload_if_needed(inst_local, inst_key)

    # 4. Publish channel manifests & detached Ed25519 .sig LAST (atomic flip)
    sig_path = channel_path.with_name(f"{channel_path.name}.sig")
    if os.environ.get(DEFAULT_KEY_ENV, "").strip():
        sig_path = sign_manifest_file(channel_path, sig_path=sig_path, key_env=DEFAULT_KEY_ENV)
    elif sig_path.is_file():
        verify_manifest_file(channel_path, sig_path=sig_path)

    ch_sha = sha256_file(channel_path)
    for ch_key in (
        f"{clean_prefix}/cas/channel-{clean_tag}.json",
        f"{clean_prefix}/cas/channel-stable.json",
    ):
        print(f"[CAS-OSS] UPLOAD CHANNEL: {ch_key}", flush=True)
        put_small_file(
            channel_path,
            ch_key,
            ak_id=ak_id,
            ak_secret=ak_secret,
            bucket=bucket,
            endpoint=endpoint,
            file_sha256=ch_sha,
            use_env_proxy=use_env_proxy,
        )
        uploaded.append(ch_key)

    if sig_path.is_file():
        sig_sha = sha256_file(sig_path)
        for sig_key in (
            f"{clean_prefix}/cas/channel-{clean_tag}.json.sig",
            f"{clean_prefix}/cas/channel-stable.json.sig",
            f"{clean_prefix}/{clean_tag}/channel-stable.json.sig",
        ):
            print(f"[CAS-OSS] UPLOAD CHANNEL SIG: {sig_key}", flush=True)
            put_small_file(
                sig_path,
                sig_key,
                ak_id=ak_id,
                ak_secret=ak_secret,
                bucket=bucket,
                endpoint=endpoint,
                file_sha256=sig_sha,
                use_env_proxy=use_env_proxy,
            )
            uploaded.append(sig_key)

    # 5. Reference-counted GC (deletes ONLY unreferenced obsolete layers; never drops active files)
    deleted: list[str] = []
    freed_bytes = 0
    all_release_objs = list_oss_objects(
        f"{clean_prefix}/",
        ak_id=ak_id,
        ak_secret=ak_secret,
        bucket=bucket,
        endpoint=endpoint,
        use_env_proxy=use_env_proxy,
    )
    if prune_unreferenced:
        obsolete = select_unreferenced_cas_keys(
            objects=all_release_objs,
            prefix=clean_prefix,
            referenced_keys=referenced_keys,
        )
        for item in obsolete:
            print(f"[CAS-OSS] GC DELETE unreferenced layer: {item['key']} ({item['size'] / 1024 / 1024:.2f} MB)", flush=True)
            delete_oss_object(
                item["key"],
                ak_id=ak_id,
                ak_secret=ak_secret,
                bucket=bucket,
                endpoint=endpoint,
                use_env_proxy=use_env_proxy,
            )
            deleted.append(item["key"])
            freed_bytes += item["size"]

    remaining_bytes = sum(int(o.get("size") or 0) for o in all_release_objs) - freed_bytes
    pct = remaining_bytes * 100.0 / OSS_PACK_QUOTA_BYTES
    print(
        f"[CAS-OSS] Storage summary: {clean_prefix}/ = {remaining_bytes / 1024 / 1024:.1f} MB "
        f"({pct:.2f}% of 40 GB OSS pack; freed {freed_bytes / 1024 / 1024:.1f} MB unreferenced)",
        flush=True,
    )
    return {
        "version": channel["version"],
        "uploaded": uploaded,
        "skipped": skipped,
        "deleted": deleted,
        "freedBytes": freed_bytes,
        "releasesTotalBytes": remaining_bytes,
        "channelUrl": oss_public_url(f"{clean_prefix}/cas/channel-stable.json", bucket=bucket, endpoint=endpoint),
    }


def check_live_cas_channel(
    *,
    bucket: str = DEFAULT_OSS_BUCKET,
    endpoint: str = DEFAULT_OSS_ENDPOINT,
    prefix: str = DEFAULT_OSS_PREFIX,
    use_env_proxy: bool = False,
) -> int:
    import requests

    clean_prefix = prefix.strip().strip("/")
    url = oss_public_url(f"{clean_prefix}/cas/channel-stable.json", bucket=bucket, endpoint=endpoint)
    sess = requests.Session()
    sess.trust_env = use_env_proxy
    r = sess.get(url, timeout=(8, 15))
    if r.status_code != 200:
        print(f"[CAS-CHECK] channel-stable.json NOT live (HTTP {r.status_code}): {url}")
        return 1
    ch = r.json()
    print(
        f"[CAS-CHECK] Channel OK: version={ch.get('version')} tag={ch.get('releaseTag')} "
        f"runtimeId={ch.get('runtime', {}).get('runtimeId')} layers={len(ch.get('layers', []))}"
    )
    ok = True
    checks = []
    if ch.get("installer", {}).get("url"):
        checks.append(("installer", ch["installer"]["url"], int(ch["installer"]["bytes"])))
    if ch.get("runtime", {}).get("url"):
        checks.append(("runtime", ch["runtime"]["url"], int(ch["runtime"]["bytes"])))
    for layer in ch.get("layers", []):
        checks.append((f"layer:{layer['id']}", layer["url"], int(layer["bytes"])))
    for label, target_url, exp_bytes in checks:
        hr = sess.head(target_url, timeout=(8, 15), allow_redirects=True)
        cl = hr.headers.get("Content-Length", "?")
        match = hr.status_code == 200 and cl.isdigit() and int(cl) == exp_bytes
        print(f"[CAS-CHECK] {'OK' if match else 'FAIL'} {label:16s}: HTTP {hr.status_code} ({cl} B / exp {exp_bytes} B)")
        if not match:
            ok = False
    return 0 if ok else 1


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass

    parser = argparse.ArgumentParser(description="UltimateDESIGN 5-layer Zstd-19 CAS packager & OSS publisher")
    parser.add_argument("--unpacked-dir", default="", help="Path to `release/win-unpacked` directory")
    parser.add_argument("--out-dir", default=str(REPO_ROOT / "release" / "cas"), help="Output directory")
    parser.add_argument("--version", default="", help="App version (e.g. 7.4.0)")
    parser.add_argument("--tag", default="", help="Release tag (e.g. v7.4.0)")
    parser.add_argument("--runtime-manifest", default="", help="Path to live runtime-manifest.json")
    parser.add_argument("--installer-exe", default="", help="Path to compiled ud-installer.exe")
    parser.add_argument("--notes", default="")
    parser.add_argument("--zstd-level", type=int, default=19)
    parser.add_argument("--reuse-live-layers", action="store_true", help="Skip re-compressing unchanged layers already live on OSS with matching layerHash")
    parser.add_argument("--upload-oss", action="store_true")
    parser.add_argument("--no-prune", action="store_true")
    parser.add_argument("--check-only", action="store_true")
    parser.add_argument("--workers", type=int, default=12)
    parser.add_argument("--repo", default=DEFAULT_REPO_SLUG)
    parser.add_argument("--bucket", default=os.environ.get("OSS_BUCKET", DEFAULT_OSS_BUCKET))
    parser.add_argument("--endpoint", default=os.environ.get("OSS_ENDPOINT", DEFAULT_OSS_ENDPOINT))
    parser.add_argument("--prefix", default=os.environ.get("OSS_RELEASE_PREFIX", DEFAULT_OSS_PREFIX))
    args = parser.parse_args()

    if args.check_only:
        return check_live_cas_channel(
            bucket=args.bucket,
            endpoint=args.endpoint,
            prefix=args.prefix,
        )

    out_dir = Path(args.out_dir).resolve()
    channel_path = out_dir / "channel-stable.json"
    if args.unpacked_dir:
        if not args.version or not args.tag or not args.runtime_manifest:
            raise SystemExit("--unpacked-dir requires --version, --tag, and --runtime-manifest")
        rt_manifest = json.loads(Path(args.runtime_manifest).read_text(encoding="utf-8"))
        channel_path, _ch, _archives = build_cas_release(
            unpacked_dir=Path(args.unpacked_dir),
            out_dir=out_dir,
            version=args.version,
            release_tag=args.tag,
            runtime_manifest=rt_manifest,
            installer_exe=Path(args.installer_exe) if args.installer_exe else None,
            notes=args.notes,
            repo_slug=args.repo,
            bucket=args.bucket,
            endpoint=args.endpoint,
            prefix=args.prefix,
            zstd_level=args.zstd_level,
            reuse_live_layers=args.reuse_live_layers,
        )

    if args.upload_oss:
        if not channel_path.is_file():
            raise SystemExit(f"Missing channel-stable.json at {channel_path}")
        summary = sync_cas_release_to_oss(
            cas_dir=out_dir,
            channel_path=channel_path,
            ak_id=os.environ.get("OSS_ACCESS_KEY_ID", "").strip(),
            ak_secret=os.environ.get("OSS_ACCESS_KEY_SECRET", "").strip(),
            bucket=args.bucket,
            endpoint=args.endpoint,
            prefix=args.prefix,
            workers=args.workers,
            prune_unreferenced=not args.no_prune,
        )
        print(f"[CAS-OSS] DONE: {json.dumps(summary, ensure_ascii=False)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
