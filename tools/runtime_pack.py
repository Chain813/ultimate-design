#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build, inspect, fetch, and sync versioned UltimateDESIGN Python + DuckDB runtime packs.

Decouples the ~1.1 GB / 18,450-file portable Python + DuckDB Spatial runtime from the
desktop Electron shell installer so:
  - Daily/shell releases only compile & ship ~690 files (~160 MB, ~60-90s end-to-end).
  - The runtime pack is rebuilt ONLY when `requirements.lock.txt` changes.
  - Users download the runtime pack once from Aliyun Beijing OSS (with GitHub fallback)
    directly onto their chosen installation drive (D:/E:), then run 100% offline.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
from typing import Any

import requests

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.sync_release_to_oss import (  # noqa: E402
    DEFAULT_OSS_BUCKET,
    DEFAULT_OSS_ENDPOINT,
    DEFAULT_OSS_PREFIX,
    delete_oss_object,
    head_remote_object,
    list_oss_objects,
    oss_public_url,
    put_multipart_file,
    put_small_file,
    sha256_file,
)

DEFAULT_REPO_SLUG = "Chain813/ultimate-design"
DEFAULT_CN_RUNTIME_BASE_URL = "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/runtime"
RUNTIME_SCHEMA_VERSION = 1
REQUIRED_RUNTIME_MODULES = (
    "duckdb",
    "fastapi",
    "pydantic",
    "geopandas",
    "shapely",
    "pyproj",
    "numpy",
    "scipy",
    "matplotlib",
    "PIL",
    "yaml",
    "docx",
    "pptx",
    "ezdxf",
    "momepy",
    "ladybug",
    "pyswmm",
    "trimesh",
    "orjson",
    "httpx",
)


def compute_runtime_id(
    repo_root: Path = REPO_ROOT,
    *,
    python_minor: str = "3.13",
    platform_tag: str = "win64",
) -> str:
    """Deterministic 12-hex runtime identifier derived from normalized requirements.lock.txt."""
    lock_file = repo_root / "requirements.lock.txt"
    if not lock_file.is_file():
        raise FileNotFoundError(f"Missing requirements.lock.txt at {lock_file}")
    lines = []
    for raw in lock_file.read_text(encoding="utf-8").splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        lines.append(stripped)
    lines.sort()
    fingerprint = f"schema={RUNTIME_SCHEMA_VERSION}\npython={python_minor}\nplatform={platform_tag}\n" + "\n".join(lines) + "\n"
    digest = hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()[:12]
    py_tag = "py" + python_minor.replace(".", "")
    return f"{py_tag}-{platform_tag}-{digest}"


def runtime_archive_name(runtime_id: str) -> str:
    return f"UltimateDESIGN-Runtime-{runtime_id}.tar.gz"


def runtime_manifest_name(runtime_id: str) -> str:
    return f"runtime-manifest-{runtime_id}.json"


def runtime_release_tag(runtime_id: str) -> str:
    return f"runtime-{runtime_id}"


def _windows_bsdtar_path() -> Path | None:
    if os.name != "nt":
        return None
    cand = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "tar.exe"
    return cand if cand.is_file() else None


def pack_runtime_archive(runtime_dir: Path, out_archive: Path) -> None:
    """Compress `runtime_dir` (containing `python/` and optionally `duckdb_extensions/`) into `.tar.gz`."""
    py_dir = runtime_dir / "python"
    if not (py_dir / "python.exe").is_file():
        raise RuntimeError(f"Runtime directory missing python/python.exe: {runtime_dir}")

    members = ["python"]
    if (runtime_dir / "duckdb_extensions").is_dir():
        members.append("duckdb_extensions")

    out_archive.parent.mkdir(parents=True, exist_ok=True)
    tmp_archive = out_archive.with_suffix(".gz.tmp")
    if tmp_archive.exists():
        tmp_archive.unlink()

    bsdtar = _windows_bsdtar_path()
    if bsdtar is not None:
        cmd = [str(bsdtar), "-czf", "-", *members]
        print(f"[RUNTIME] Packing via native bsdtar (cwd={runtime_dir}): {' '.join(cmd)}", flush=True)
        with tmp_archive.open("wb") as out_fh:
            subprocess.run(cmd, cwd=str(runtime_dir), stdout=out_fh, check=True)
    else:
        print(f"[RUNTIME] Packing via Python tarfile: {tmp_archive}", flush=True)
        with tarfile.open(tmp_archive, "w:gz", compresslevel=6) as tf:
            for member in members:
                tf.add(runtime_dir / member, arcname=member)

    if out_archive.exists():
        out_archive.unlink()
    tmp_archive.rename(out_archive)


def build_runtime_pack(
    *,
    runtime_dir: Path,
    out_dir: Path,
    runtime_id: str,
    repo_slug: str = DEFAULT_REPO_SLUG,
    download_base_url: str = DEFAULT_CN_RUNTIME_BASE_URL,
    python_version: str = "3.13",
) -> tuple[Path, Path, dict[str, Any]]:
    """Build versioned `.tar.gz` runtime archive and `runtime-manifest.json`."""
    out_dir.mkdir(parents=True, exist_ok=True)
    archive_name = runtime_archive_name(runtime_id)
    archive_path = out_dir / archive_name
    pack_runtime_archive(runtime_dir, archive_path)

    digest = sha256_file(archive_path)
    byte_size = archive_path.stat().st_size
    built_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    rel_tag = runtime_release_tag(runtime_id)
    gh_url = f"https://github.com/{repo_slug}/releases/download/{rel_tag}/{archive_name}"
    oss_base = download_base_url.strip().rstrip("/")
    primary_url = f"{oss_base}/{archive_name}" if oss_base and oss_base.lower() != "github" else gh_url
    mirrors = [gh_url] if gh_url != primary_url else []

    manifest: dict[str, Any] = {
        "schemaVersion": RUNTIME_SCHEMA_VERSION,
        "runtimeId": runtime_id,
        "pythonVersion": python_version,
        "platform": "win32",
        "arch": "x64",
        "archiveName": archive_name,
        "releaseTag": rel_tag,
        "downloadUrl": primary_url,
        "mirrors": mirrors,
        "sha256": digest,
        "bytes": byte_size,
        "builtAt": built_at,
        "requiredModules": list(REQUIRED_RUNTIME_MODULES),
    }

    payload = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    manifest_generic = out_dir / "runtime-manifest.json"
    manifest_versioned = out_dir / runtime_manifest_name(runtime_id)
    manifest_generic.write_text(payload, encoding="utf-8")
    manifest_versioned.write_text(payload, encoding="utf-8")

    print(
        f"[RUNTIME] Built {archive_path} ({byte_size / 1024 / 1024:.2f} MB, sha256={digest[:12]}...)",
        flush=True,
    )
    return archive_path, manifest_versioned, manifest


def check_runtime_live(
    runtime_id: str,
    *,
    bucket: str = DEFAULT_OSS_BUCKET,
    endpoint: str = DEFAULT_OSS_ENDPOINT,
    prefix: str = DEFAULT_OSS_PREFIX,
    repo_slug: str = DEFAULT_REPO_SLUG,
    use_env_proxy: bool = False,
) -> dict[str, Any] | None:
    """Fetch `runtime-manifest-<runtimeId>.json` from OSS (fallback GitHub) and verify archive HTTP 200."""
    clean_prefix = prefix.strip().strip("/")
    m_name = runtime_manifest_name(runtime_id)
    rel_tag = runtime_release_tag(runtime_id)
    candidates = [
        (oss_public_url(f"{clean_prefix}/runtime/{m_name}", bucket=bucket, endpoint=endpoint), False),
        (f"https://github.com/{repo_slug}/releases/download/{rel_tag}/{m_name}", True),
    ]
    for url, allow_proxy in candidates:
        sess = requests.Session()
        sess.trust_env = use_env_proxy or allow_proxy
        try:
            r = sess.get(url, timeout=(8, 15), allow_redirects=True)
            if r.status_code != 200:
                continue
            manifest = r.json()
            if manifest.get("runtimeId") != runtime_id:
                continue
            sha = str(manifest.get("sha256") or "").strip().lower()
            exp_bytes = int(manifest.get("bytes") or 0)
            dl_url = str(manifest.get("downloadUrl") or "").strip()
            if len(sha) != 64 or exp_bytes <= 0 or not dl_url:
                continue
            hr = sess.head(dl_url, timeout=(8, 15), allow_redirects=True)
            cl = hr.headers.get("Content-Length", "")
            if hr.status_code == 200 and cl.isdigit() and int(cl) == exp_bytes:
                return manifest
        except Exception:
            continue
    return None


def sync_runtime_pack_to_oss(
    *,
    archive_path: Path,
    manifest_path: Path,
    runtime_id: str,
    bucket: str = DEFAULT_OSS_BUCKET,
    endpoint: str = DEFAULT_OSS_ENDPOINT,
    prefix: str = DEFAULT_OSS_PREFIX,
    ak_id: str = "",
    ak_secret: str = "",
    workers: int = 8,
    force: bool = False,
    prune_old: bool = False,
    keep_runtimes: int = 1,
    use_env_proxy: bool = False,
) -> dict[str, Any]:
    """Upload runtime `.tar.gz` first, HEAD-verify, then upload manifest, then optionally prune old runtimes."""
    if not ak_id or not ak_secret:
        raise RuntimeError("Missing OSS_ACCESS_KEY_ID / OSS_ACCESS_KEY_SECRET for runtime sync")
    clean_prefix = prefix.strip().strip("/")
    archive_key = f"{clean_prefix}/runtime/{archive_path.name}"
    local_size = archive_path.stat().st_size
    local_sha = sha256_file(archive_path)

    existing = None if force else head_remote_object(
        archive_key, bucket=bucket, endpoint=endpoint, use_env_proxy=use_env_proxy
    )
    uploaded: list[str] = []
    skipped: list[str] = []
    if existing and existing["size"] == local_size and (not existing["sha256"] or existing["sha256"] == local_sha):
        print(f"[RUNTIME-OSS] SKIP (already synced): {archive_key} ({local_size / 1024 / 1024:.2f} MB)", flush=True)
        skipped.append(archive_key)
    else:
        print(f"[RUNTIME-OSS] UPLOAD: {archive_path.name} -> {archive_key} ({local_size / 1024 / 1024:.2f} MB)", flush=True)
        put_multipart_file(
            archive_path,
            archive_key,
            ak_id=ak_id,
            ak_secret=ak_secret,
            bucket=bucket,
            endpoint=endpoint,
            file_sha256=local_sha,
            workers=workers,
            use_env_proxy=use_env_proxy,
        )
        verify = head_remote_object(archive_key, bucket=bucket, endpoint=endpoint, use_env_proxy=use_env_proxy)
        if not verify or verify["size"] != local_size:
            raise RuntimeError(f"Post-upload HEAD verification failed for {archive_key}: {verify}")
        uploaded.append(archive_key)

    manifest_sha = sha256_file(manifest_path)
    for m_key in (
        f"{clean_prefix}/runtime/{runtime_manifest_name(runtime_id)}",
        f"{clean_prefix}/runtime/latest-runtime-manifest.json",
    ):
        print(f"[RUNTIME-OSS] UPLOAD MANIFEST: {m_key}", flush=True)
        put_small_file(
            manifest_path,
            m_key,
            ak_id=ak_id,
            ak_secret=ak_secret,
            bucket=bucket,
            endpoint=endpoint,
            file_sha256=manifest_sha,
            use_env_proxy=use_env_proxy,
        )
        uploaded.append(m_key)

    deleted: list[str] = []
    if prune_old:
        keep_keys = {
            archive_key,
            f"{clean_prefix}/runtime/{runtime_manifest_name(runtime_id)}",
            f"{clean_prefix}/runtime/latest-runtime-manifest.json",
        }
        objs = list_oss_objects(
            f"{clean_prefix}/runtime/",
            ak_id=ak_id,
            ak_secret=ak_secret,
            bucket=bucket,
            endpoint=endpoint,
            use_env_proxy=use_env_proxy,
        )
        # Keep only the current runtime pack when keep_runtimes == 1
        if max(1, int(keep_runtimes)) == 1:
            for obj in objs:
                k = str(obj.get("key") or "").lstrip("/")
                if k in keep_keys or not k.startswith(f"{clean_prefix}/runtime/"):
                    continue
                print(f"[RUNTIME-OSS] PRUNE DELETE: {k}", flush=True)
                delete_oss_object(
                    k,
                    ak_id=ak_id,
                    ak_secret=ak_secret,
                    bucket=bucket,
                    endpoint=endpoint,
                    use_env_proxy=use_env_proxy,
                )
                deleted.append(k)

    return {
        "runtimeId": runtime_id,
        "uploaded": uploaded,
        "skipped": skipped,
        "deleted": deleted,
        "archiveUrl": oss_public_url(archive_key, bucket=bucket, endpoint=endpoint),
    }


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass

    parser = argparse.ArgumentParser(description="UltimateDESIGN decoupled Python + DuckDB runtime pack tool")
    parser.add_argument("--print-id", action="store_true", help="Print deterministic runtimeId for current requirements.lock.txt")
    parser.add_argument("--check-live", action="store_true", help="Exit 0 if current runtimeId is live on OSS/GitHub (prints manifest JSON), else exit 1")
    parser.add_argument("--fetch-manifest", default="", help="Download live runtime-manifest.json for current runtimeId to this path")
    parser.add_argument("--build-from-dir", default="", help="Pack an already-staged runtime directory (containing python/ + duckdb_extensions/)")
    parser.add_argument("--out-dir", default=str(REPO_ROOT / "release" / "runtime-pack"), help="Output directory for built runtime archive & manifest")
    parser.add_argument("--upload-oss", action="store_true", help="Upload built runtime archive & manifest to Aliyun Beijing OSS")
    parser.add_argument("--prune-old-runtimes", action="store_true", help="Delete superseded runtime packs under releases/runtime/ after upload")
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--repo", default=DEFAULT_REPO_SLUG)
    parser.add_argument("--bucket", default=os.environ.get("OSS_BUCKET", DEFAULT_OSS_BUCKET))
    parser.add_argument("--endpoint", default=os.environ.get("OSS_ENDPOINT", DEFAULT_OSS_ENDPOINT))
    parser.add_argument("--prefix", default=os.environ.get("OSS_RELEASE_PREFIX", DEFAULT_OSS_PREFIX))
    args = parser.parse_args()

    runtime_id = compute_runtime_id(REPO_ROOT)
    if args.print_id:
        print(runtime_id)
        return 0

    if args.check_live or args.fetch_manifest:
        manifest = check_runtime_live(
            runtime_id,
            bucket=args.bucket,
            endpoint=args.endpoint,
            prefix=args.prefix,
            repo_slug=args.repo,
        )
        if manifest is None:
            print(f"[RUNTIME] NOT LIVE: {runtime_id}", file=sys.stderr)
            return 1
        if args.fetch_manifest:
            out_p = Path(args.fetch_manifest)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(f"[RUNTIME] Saved live runtime manifest -> {out_p} ({runtime_id})")
        else:
            print(json.dumps(manifest, ensure_ascii=False, indent=2))
        return 0

    if args.build_from_dir:
        out_dir = Path(args.out_dir).resolve()
        archive_path, manifest_path, _manifest = build_runtime_pack(
            runtime_dir=Path(args.build_from_dir).resolve(),
            out_dir=out_dir,
            runtime_id=runtime_id,
            repo_slug=args.repo,
            download_base_url=f"https://{args.bucket}.{args.endpoint}/{args.prefix.strip('/')}/runtime",
        )
        if args.upload_oss:
            summary = sync_runtime_pack_to_oss(
                archive_path=archive_path,
                manifest_path=manifest_path,
                runtime_id=runtime_id,
                bucket=args.bucket,
                endpoint=args.endpoint,
                prefix=args.prefix,
                ak_id=os.environ.get("OSS_ACCESS_KEY_ID", "").strip(),
                ak_secret=os.environ.get("OSS_ACCESS_KEY_SECRET", "").strip(),
                workers=args.workers,
                prune_old=args.prune_old_runtimes,
            )
            print(f"[RUNTIME-OSS] DONE: {json.dumps(summary, ensure_ascii=False)}")
        return 0

    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
