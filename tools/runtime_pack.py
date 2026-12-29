#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build, inspect, fetch, and sync versioned UltimateDESIGN Python + DuckDB runtime packs.

Decouples the portable Python 3.13 + DuckDB Spatial runtime from the desktop Electron shell,
slimming out verified zero-backend-import legacy Streamlit/dev packages (~125 MB saved)
and compressing at Zstandard level 19 (`.tar.zst`, ~240-260 MB) for fast China OSS delivery
and 3-5x faster streaming extraction via `ud-launcher.exe --extract-tar-zst`.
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
RUNTIME_SCHEMA_VERSION = 2

# Verified legacy Streamlit web-shell & dev/test packages never imported by `desktop/backend`.
# Explicitly RETAINED: markitdown (+ magika/onnxruntime), pymupdf (fitz), jieba, sklearn, momepy,
# geopandas, duckdb, ezdxf, trimesh, ladybug, pyswmm, python-docx, python-pptx, fastapi, uvicorn.
DESKTOP_RUNTIME_EXCLUDE_DIRS: tuple[str, ...] = (
    "__pycache__",
    "tests",
    "test",
    "selenium",
    "webdriver_manager",
    "speech_recognition",
    "pydub",
    "youtube_transcript_api",
    "pytest",
    "_pytest",
    "xdist",
    "execnet",
    "iniconfig",
    "pluggy",
    "ruff",
    "mypy",
    "pre_commit",
    "virtualenv",
    "distlib",
    "nodeenv",
    "identify",
    "cfgv",
    "pip",
    "wheel",
    "setuptools",
    "pkg_resources",
    "streamlit",
    "streamlit_folium",
    "folium",
    "branca",
    "plotly",
    "pydeck",
    "altair",
    "narwhals",
    "webview",
    "pywebview",
    "pythonnet",
    "clr_loader",
    "proxy_tools",
    "bottle",
    "tornado",
    "watchdog",
    "git",
    "gitdb",
    "smmap",
)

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
    "fitz",
    "jieba",
    "markitdown",
    "sklearn",
)


def compute_runtime_id(
    repo_root: Path = REPO_ROOT,
    *,
    python_minor: str = "3.13",
    platform_tag: str = "win64",
    archive_format: str = "tar.zst",
) -> str:
    """Deterministic 12-hex runtime identifier derived from requirements.lock.txt + desktop profile."""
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
    excludes = ",".join(sorted(DESKTOP_RUNTIME_EXCLUDE_DIRS))
    fingerprint = (
        f"schema={RUNTIME_SCHEMA_VERSION}\n"
        f"flavor=desktop\n"
        f"format={archive_format}\n"
        f"python={python_minor}\n"
        f"platform={platform_tag}\n"
        f"excludes={excludes}\n"
        + "\n".join(lines)
        + "\n"
    )
    digest = hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()[:12]
    py_tag = "py" + python_minor.replace(".", "")
    return f"{py_tag}-desktop-{platform_tag}-{digest}"


def runtime_archive_name(runtime_id: str, archive_format: str = "tar.zst") -> str:
    ext = "tar.zst" if archive_format == "tar.zst" else "tar.gz"
    return f"UltimateDESIGN-Runtime-{runtime_id}.{ext}"


def runtime_manifest_name(runtime_id: str) -> str:
    return f"runtime-manifest-{runtime_id}.json"


def runtime_release_tag(runtime_id: str) -> str:
    return f"runtime-{runtime_id}"


def _windows_bsdtar_path() -> Path | None:
    if os.name != "nt":
        return None
    cand = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "tar.exe"
    return cand if cand.is_file() else None


def _bsdtar_supports_zstd(tar_exe: Path) -> bool:
    try:
        out = subprocess.check_output([str(tar_exe), "--version"], text=True, stderr=subprocess.STDOUT)
        return "libzstd" in out.lower()
    except Exception:
        return False


def create_tar_zst_archive(
    root_dir: Path,
    members: list[str],
    out_archive: Path,
    *,
    zstd_level: int = 19,
) -> None:
    """Create a deterministic Zstandard-compressed `.tar.zst` archive from `members` inside `root_dir`.

    Prefers native Windows `bsdtar --zstd --options zstd:compression-level=19` (multi-100 MB/s C),
    falling back to `zstd` CLI or Python `zstandard` + `tarfile` on systems without libzstd bsdtar.
    """
    out_archive.parent.mkdir(parents=True, exist_ok=True)
    tmp_archive = out_archive.with_name(out_archive.name + ".tmp")
    if tmp_archive.exists():
        tmp_archive.unlink()

    try:
        try:
            import zstandard as zstd  # type: ignore[import-not-found]
        except Exception:
            zstd = None

        if zstd is not None:
            # Multi-threaded libzstd (uses all runner cores; 3-4x faster than single-threaded Windows bsdtar)
            cctx = zstd.ZstdCompressor(level=zstd_level, threads=-1)
            with tmp_archive.open("wb") as raw_fh, cctx.stream_writer(raw_fh) as zfh:
                with tarfile.open(fileobj=zfh, mode="w|", format=tarfile.PAX_FORMAT) as tf:
                    for rel in members:
                        tf.add(root_dir / rel, arcname=rel)
        elif shutil.which("zstd"):
            zstd_bin = shutil.which("zstd")
            assert zstd_bin is not None
            with tmp_archive.open("wb") as out_fh:
                proc = subprocess.Popen(
                    [zstd_bin, f"-{zstd_level}", "-T0", "-q", "-c"],
                    stdin=subprocess.PIPE,
                    stdout=out_fh,
                )
                assert proc.stdin is not None
                with tarfile.open(fileobj=proc.stdin, mode="w|", format=tarfile.PAX_FORMAT) as tf:
                    for rel in members:
                        tf.add(root_dir / rel, arcname=rel)
                proc.stdin.close()
                rc = proc.wait()
                if rc != 0:
                    raise RuntimeError(f"zstd exited with status {rc}")
        else:
            bsdtar = _windows_bsdtar_path()
            if bsdtar is None or not _bsdtar_supports_zstd(bsdtar):
                raise RuntimeError("No zstd compressor available (install zstandard or zstd)")
            cmd = [
                str(bsdtar),
                "--zstd",
                "--options",
                f"zstd:compression-level={zstd_level}",
                "-cf",
                "-",
                *members,
            ]
            with tmp_archive.open("wb") as out_fh:
                subprocess.run(cmd, cwd=str(root_dir), stdout=out_fh, check=True)
    except Exception:
        if tmp_archive.exists():
            tmp_archive.unlink(missing_ok=True)
        raise

    if out_archive.exists():
        out_archive.unlink()
    tmp_archive.rename(out_archive)


def pack_runtime_archive(
    runtime_dir: Path,
    out_archive: Path,
    *,
    archive_format: str = "tar.zst",
    zstd_level: int = 19,
) -> int:
    """Compress `runtime_dir` (containing `python/` and optionally `duckdb_extensions/`).
    Returns total unpacked byte size.
    """
    py_dir = runtime_dir / "python"
    if not (py_dir / "python.exe").is_file():
        raise RuntimeError(f"Runtime directory missing python/python.exe: {runtime_dir}")

    members = ["python"]
    if (runtime_dir / "duckdb_extensions").is_dir():
        members.append("duckdb_extensions")

    unpacked_bytes = sum(
        f.stat().st_size
        for m in members
        for f in (runtime_dir / m).rglob("*")
        if f.is_file()
    )

    if archive_format == "tar.zst":
        print(
            f"[RUNTIME] Packing zstd-{zstd_level} archive {out_archive.name} "
            f"(unpacked {unpacked_bytes / 1024 / 1024:.1f} MB)...",
            flush=True,
        )
        create_tar_zst_archive(runtime_dir, members, out_archive, zstd_level=zstd_level)
        return unpacked_bytes

    out_archive.parent.mkdir(parents=True, exist_ok=True)
    tmp_archive = out_archive.with_name(out_archive.name + ".tmp")
    if tmp_archive.exists():
        tmp_archive.unlink()
    bsdtar = _windows_bsdtar_path()
    if bsdtar is not None:
        cmd = [str(bsdtar), "-czf", "-", *members]
        with tmp_archive.open("wb") as out_fh:
            subprocess.run(cmd, cwd=str(runtime_dir), stdout=out_fh, check=True)
    else:
        with tarfile.open(tmp_archive, "w:gz", compresslevel=6) as tf:
            for member in members:
                tf.add(runtime_dir / member, arcname=member)
    if out_archive.exists():
        out_archive.unlink()
    tmp_archive.rename(out_archive)
    return unpacked_bytes


def build_runtime_pack(
    *,
    runtime_dir: Path,
    out_dir: Path,
    runtime_id: str,
    repo_slug: str = DEFAULT_REPO_SLUG,
    download_base_url: str = DEFAULT_CN_RUNTIME_BASE_URL,
    python_version: str = "3.13",
    archive_format: str = "tar.zst",
    zstd_level: int = 19,
) -> tuple[Path, Path, dict[str, Any]]:
    """Build versioned `.tar.zst` (or `.tar.gz`) runtime archive and `runtime-manifest.json`."""
    out_dir.mkdir(parents=True, exist_ok=True)
    archive_name = runtime_archive_name(runtime_id, archive_format=archive_format)
    archive_path = out_dir / archive_name
    unpacked_bytes = pack_runtime_archive(
        runtime_dir,
        archive_path,
        archive_format=archive_format,
        zstd_level=zstd_level,
    )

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
        "archiveFormat": archive_format,
        "archiveName": archive_name,
        "releaseTag": rel_tag,
        "downloadUrl": primary_url,
        "url": primary_url,
        "mirrors": mirrors,
        "sha256": digest,
        "bytes": byte_size,
        "unpackedBytes": unpacked_bytes,
        "builtAt": built_at,
        "requiredModules": list(REQUIRED_RUNTIME_MODULES),
    }

    payload = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    manifest_generic = out_dir / "runtime-manifest.json"
    manifest_versioned = out_dir / runtime_manifest_name(runtime_id)
    manifest_generic.write_text(payload, encoding="utf-8")
    manifest_versioned.write_text(payload, encoding="utf-8")

    print(
        f"[RUNTIME] Built {archive_path} ({byte_size / 1024 / 1024:.2f} MB compressed / "
        f"{unpacked_bytes / 1024 / 1024:.1f} MB unpacked, sha256={digest[:12]}...)",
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
            dl_url = str(manifest.get("downloadUrl") or manifest.get("url") or "").strip()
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
    """Upload runtime archive first, HEAD-verify, then upload manifest, then optionally prune old runtimes."""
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

    parser = argparse.ArgumentParser(description="UltimateDESIGN decoupled desktop Python + DuckDB runtime pack tool")
    parser.add_argument("--print-id", action="store_true", help="Print deterministic runtimeId for current requirements.lock.txt")
    parser.add_argument("--check-live", action="store_true", help="Exit 0 if current runtimeId is live on OSS/GitHub")
    parser.add_argument("--fetch-manifest", default="", help="Download live runtime-manifest.json for current runtimeId to this path")
    parser.add_argument("--build-from-dir", default="", help="Pack an already-staged runtime directory (containing python/ + duckdb_extensions/)")
    parser.add_argument("--out-dir", default=str(REPO_ROOT / "release" / "runtime-pack"), help="Output directory")
    parser.add_argument("--format", choices=["tar.zst", "tar.gz"], default="tar.zst", help="Archive compression format (default: tar.zst)")
    parser.add_argument("--zstd-level", type=int, default=19, help="Zstandard compression level (default: 19)")
    parser.add_argument("--upload-oss", action="store_true", help="Upload built runtime archive & manifest to Aliyun Beijing OSS")
    parser.add_argument("--prune-old-runtimes", action="store_true", help="Delete superseded runtime packs under releases/runtime/ after upload")
    parser.add_argument("--workers", type=int, default=12)
    parser.add_argument("--repo", default=DEFAULT_REPO_SLUG)
    parser.add_argument("--bucket", default=os.environ.get("OSS_BUCKET", DEFAULT_OSS_BUCKET))
    parser.add_argument("--endpoint", default=os.environ.get("OSS_ENDPOINT", DEFAULT_OSS_ENDPOINT))
    parser.add_argument("--prefix", default=os.environ.get("OSS_RELEASE_PREFIX", DEFAULT_OSS_PREFIX))
    args = parser.parse_args()

    runtime_id = compute_runtime_id(REPO_ROOT, archive_format=args.format)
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
            archive_format=args.format,
            zstd_level=args.zstd_level,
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
