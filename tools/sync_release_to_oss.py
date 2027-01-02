#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Sync UltimateDESIGN desktop release artifacts (.exe, .blockmap, .zip, SHA256SUMS, manifest)
to Aliyun Beijing OSS (`geodatachain.oss-cn-beijing.aliyuncs.com/releases/`) for fast direct
downloads in Mainland China.

Zero third-party OSS SDK required (stdlib HMAC-SHA1 + requests, supporting concurrent
Aliyun OSS Multipart Upload for 500+ MB Windows installers).

Credentials are read strictly from environment variables (never hardcoded):
  OSS_ACCESS_KEY_ID
  OSS_ACCESS_KEY_SECRET

Optional overrides:
  OSS_BUCKET          (default: geodatachain)
  OSS_ENDPOINT        (default: oss-cn-beijing.aliyuncs.com)
  OSS_RELEASE_PREFIX  (default: releases)

Atomic publish order:
  1. Upload versioned binaries FIRST under `<prefix>/<tag>/` with long-term cache headers.
  2. HEAD-verify every uploaded binary matches exact local byte length.
  3. Upload `<prefix>/<tag>/hot-update-manifest.json` AND `<prefix>/hot-update-manifest.json`
     LAST with `Cache-Control: no-cache, max-age=60` so clients never read a manifest
     pointing to an unavailable asset.

Usage:
  # Check live OSS status (no credentials required):
  python tools/sync_release_to_oss.py --check-only --tag v7.4.0

  # Sync local directory of artifacts:
  python tools/sync_release_to_oss.py --tag v7.4.0 --dir release/

  # Pull assets from a GitHub Release via `gh` and push directly to OSS:
  python tools/sync_release_to_oss.py --tag v7.4.0 --from-gh-release v7.4.0
"""

from __future__ import annotations

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor, as_completed
from email.utils import formatdate
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any
from urllib.parse import quote
import xml.etree.ElementTree as ET

import requests

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.sign_manifest import DEFAULT_KEY_ENV, sign_manifest_file, verify_manifest_file  # noqa: E402

DEFAULT_OSS_BUCKET = "geodatachain"
DEFAULT_OSS_ENDPOINT = "oss-cn-beijing.aliyuncs.com"
DEFAULT_OSS_PREFIX = "releases"
MULTIPART_THRESHOLD_BYTES = 16 * 1024 * 1024  # 16 MB
PART_SIZE_BYTES = 8 * 1024 * 1024  # 8 MB parts
UPLOAD_ALLOWED_PATTERNS = (
    "UltimateDESIGN-Installer.exe",
    "UltimateDESIGN-Setup-*-x64.exe",
    "UltimateDESIGN-Setup-*-x64.exe.blockmap",
    "UltimateDESIGN-HotUpdate-*.zip",
    "SHA256SUMS.txt",
    "hot-update-manifest.json",
)

_PRINT_LOCK = threading.Lock()


def _log(msg: str) -> None:
    with _PRINT_LOCK:
        print(msg, flush=True)


def oss_public_url(
    object_key: str,
    *,
    bucket: str = DEFAULT_OSS_BUCKET,
    endpoint: str = DEFAULT_OSS_ENDPOINT,
    query: str = "",
) -> str:
    base = f"https://{bucket}.{endpoint}/{object_key.lstrip('/')}"
    return f"{base}?{query}" if query else base


def build_oss_auth_headers(
    method: str,
    object_key: str,
    ak_id: str,
    ak_secret: str,
    *,
    bucket: str = DEFAULT_OSS_BUCKET,
    content_type: str = "",
    subresource: str = "",
    oss_headers: dict[str, str] | None = None,
    date_str: str | None = None,
) -> dict[str, str]:
    """Build Aliyun OSS REST v1 HMAC-SHA1 Authorization headers (zero SDK)."""
    dt = date_str or formatdate(usegmt=True)
    canon_oss = ""
    norm_oss_headers: dict[str, str] = {}
    if oss_headers:
        for k, v in sorted((k.lower().strip(), str(v).strip()) for k, v in oss_headers.items()):
            if k.startswith("x-oss-"):
                norm_oss_headers[k] = v
                canon_oss += f"{k}:{v}\n"

    key_clean = object_key.lstrip("/")
    canonical_resource = f"/{bucket}/{key_clean}"
    if subresource:
        canonical_resource = f"{canonical_resource}?{subresource}"

    string_to_sign = f"{method.upper()}\n\n{content_type}\n{dt}\n{canon_oss}{canonical_resource}"
    sig = base64.b64encode(
        hmac.new(ak_secret.encode("utf-8"), string_to_sign.encode("utf-8"), hashlib.sha1).digest()
    ).decode("ascii")

    headers: dict[str, str] = {
        "Date": dt,
        "Authorization": f"OSS {ak_id}:{sig}",
    }
    if content_type:
        headers["Content-Type"] = content_type
    headers.update(norm_oss_headers)
    return headers


def content_type_for_name(filename: str) -> str:
    lower = filename.lower()
    if lower.endswith(".json") or lower.endswith(".sig"):
        return "application/json; charset=utf-8"
    if lower.endswith(".txt"):
        return "text/plain; charset=utf-8"
    if lower.endswith(".zip"):
        return "application/zip"
    if lower.endswith(".zst"):
        return "application/zstd"
    if lower.endswith(".exe"):
        return "application/vnd.microsoft.portable-executable"
    return "application/octet-stream"


def cache_control_for_name(filename: str) -> str:
    lower = filename.lower()
    if (
        lower.endswith(".sig")
        or lower in {"hot-update-manifest.json", "channel-stable.json", "latest-runtime-manifest.json"}
    ):
        return "no-cache, max-age=60"
    return "public, max-age=31536000, immutable"


def discover_release_files(root_dir: Path) -> tuple[list[Path], Path | None]:
    """Discover release assets in `root_dir`, returning `(binaries_first, manifest_or_none)`."""
    by_name: dict[str, Path] = {}
    for pattern in UPLOAD_ALLOWED_PATTERNS:
        for p in sorted(root_dir.rglob(pattern)):
            if p.is_file():
                by_name[p.name] = p

    manifest = by_name.pop("hot-update-manifest.json", None)
    # Deterministic order: large installer -> blockmap -> hot zips -> SHA256SUMS
    def _sort_key(p: Path) -> tuple[int, str]:
        n = p.name.lower()
        if n.endswith(".exe"):
            return (0, n)
        if n.endswith(".blockmap"):
            return (1, n)
        if n.endswith(".zip"):
            return (2, n)
        return (3, n)

    binaries = sorted(by_name.values(), key=_sort_key)
    return binaries, manifest


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def _make_session(use_env_proxy: bool = False) -> requests.Session:
    sess = requests.Session()
    sess.trust_env = use_env_proxy
    return sess


def head_remote_object(
    object_key: str,
    *,
    bucket: str = DEFAULT_OSS_BUCKET,
    endpoint: str = DEFAULT_OSS_ENDPOINT,
    use_env_proxy: bool = False,
) -> dict[str, Any] | None:
    sess = _make_session(use_env_proxy=use_env_proxy)
    try:
        r = sess.head(oss_public_url(object_key, bucket=bucket, endpoint=endpoint), timeout=(8, 15))
        if r.status_code == 200:
            cl = r.headers.get("Content-Length")
            return {
                "size": int(cl) if cl and cl.isdigit() else 0,
                "sha256": str(r.headers.get("x-oss-meta-sha256") or "").strip().lower(),
                "etag": str(r.headers.get("ETag") or "").strip('"'),
            }
    except Exception:
        pass
    return None


def put_small_file(
    local_path: Path,
    object_key: str,
    *,
    ak_id: str,
    ak_secret: str,
    bucket: str,
    endpoint: str,
    file_sha256: str,
    use_env_proxy: bool = False,
    max_retries: int = 3,
) -> None:
    ct = content_type_for_name(local_path.name)
    cc = cache_control_for_name(local_path.name)
    data = local_path.read_bytes()
    url = oss_public_url(object_key, bucket=bucket, endpoint=endpoint)

    last_err: Exception | None = None
    for attempt in range(1, max_retries + 1):
        headers = build_oss_auth_headers(
            "PUT",
            object_key,
            ak_id,
            ak_secret,
            bucket=bucket,
            content_type=ct,
            oss_headers={"x-oss-meta-sha256": file_sha256},
        )
        headers["Cache-Control"] = cc
        headers["Content-Length"] = str(len(data))
        sess = _make_session(use_env_proxy=use_env_proxy)
        try:
            resp = sess.put(url, headers=headers, data=data, timeout=(10, 120))
            if resp.status_code in (200, 201):
                return
            raise RuntimeError(f"OSS PUT HTTP {resp.status_code}: {resp.text[:300]}")
        except Exception as exc:
            last_err = exc
            if attempt < max_retries:
                time.sleep(min(5.0, 1.5 * attempt))
    raise RuntimeError(f"Failed to upload {object_key} after {max_retries} attempts: {last_err}")


def put_multipart_file(
    local_path: Path,
    object_key: str,
    *,
    ak_id: str,
    ak_secret: str,
    bucket: str,
    endpoint: str,
    file_sha256: str,
    part_size: int = PART_SIZE_BYTES,
    workers: int = 4,
    use_env_proxy: bool = False,
    max_retries: int = 3,
) -> None:
    """Concurrent Aliyun OSS Multipart Upload for large installer binaries."""
    file_size = local_path.stat().st_size
    ct = content_type_for_name(local_path.name)
    cc = cache_control_for_name(local_path.name)

    # 1. InitiateMultipartUpload
    init_headers = build_oss_auth_headers(
        "POST",
        object_key,
        ak_id,
        ak_secret,
        bucket=bucket,
        content_type=ct,
        subresource="uploads",
        oss_headers={"x-oss-meta-sha256": file_sha256},
    )
    init_headers["Cache-Control"] = cc
    sess = _make_session(use_env_proxy=use_env_proxy)
    init_resp = sess.post(
        oss_public_url(object_key, bucket=bucket, endpoint=endpoint, query="uploads"),
        headers=init_headers,
        timeout=(10, 30),
    )
    if init_resp.status_code != 200:
        raise RuntimeError(f"InitiateMultipartUpload HTTP {init_resp.status_code}: {init_resp.text[:300]}")
    root = ET.fromstring(init_resp.text)
    upload_id_el = root.find(".//{*}UploadId")
    if upload_id_el is None or not upload_id_el.text:
        raise RuntimeError(f"InitiateMultipartUpload missing UploadId: {init_resp.text[:300]}")
    upload_id = upload_id_el.text.strip()

    n_parts = (file_size + part_size - 1) // part_size
    _log(f"[OSS] Multipart init {object_key}: {file_size / 1024 / 1024:.2f} MB in {n_parts} parts ({workers} workers)")

    def _upload_part(part_no: int) -> tuple[int, str]:
        offset = (part_no - 1) * part_size
        length = min(part_size, file_size - offset)
        with local_path.open("rb") as fh:
            fh.seek(offset)
            chunk = fh.read(length)
        sub = f"partNumber={part_no}&uploadId={upload_id}"
        url = oss_public_url(object_key, bucket=bucket, endpoint=endpoint, query=sub)
        last_err: Exception | None = None
        for attempt in range(1, max_retries + 1):
            p_headers = build_oss_auth_headers(
                "PUT",
                object_key,
                ak_id,
                ak_secret,
                bucket=bucket,
                content_type="application/octet-stream",
                subresource=sub,
            )
            p_headers["Content-Length"] = str(len(chunk))
            p_sess = _make_session(use_env_proxy=use_env_proxy)
            try:
                r = p_sess.put(url, headers=p_headers, data=chunk, timeout=(15, 180))
                if r.status_code == 200:
                    etag = r.headers.get("ETag", "").strip()
                    if not etag:
                        raise RuntimeError("Missing ETag in UploadPart response")
                    return part_no, etag
                raise RuntimeError(f"UploadPart #{part_no} HTTP {r.status_code}: {r.text[:200]}")
            except Exception as exc:
                last_err = exc
                if attempt < max_retries:
                    time.sleep(min(6.0, 1.5 * attempt))
        raise RuntimeError(f"UploadPart #{part_no} failed: {last_err}")

    etags: dict[int, str] = {}
    try:
        completed = 0
        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            futs = [pool.submit(_upload_part, pno) for pno in range(1, n_parts + 1)]
            for fut in as_completed(futs):
                pno, etag = fut.result()
                etags[pno] = etag
                completed += 1
                if completed % 10 == 0 or completed == n_parts:
                    _log(f"[OSS]   {object_key}: {completed}/{n_parts} parts uploaded")

        # 3. CompleteMultipartUpload
        xml_parts = ["<CompleteMultipartUpload>"]
        for pno in range(1, n_parts + 1):
            xml_parts.append(f"<Part><PartNumber>{pno}</PartNumber><ETag>{etags[pno]}</ETag></Part>")
        xml_parts.append("</CompleteMultipartUpload>")
        body = "".join(xml_parts).encode("utf-8")

        sub = f"uploadId={upload_id}"
        comp_headers = build_oss_auth_headers(
            "POST",
            object_key,
            ak_id,
            ak_secret,
            bucket=bucket,
            content_type="application/xml",
            subresource=sub,
        )
        comp_headers["Content-Length"] = str(len(body))
        comp_resp = sess.post(
            oss_public_url(object_key, bucket=bucket, endpoint=endpoint, query=sub),
            headers=comp_headers,
            data=body,
            timeout=(15, 60),
        )
        if comp_resp.status_code != 200:
            raise RuntimeError(f"CompleteMultipartUpload HTTP {comp_resp.status_code}: {comp_resp.text[:300]}")
    except Exception:
        # Cleanly abort multipart upload so no orphan parts leak storage fees
        try:
            sub = f"uploadId={upload_id}"
            abort_headers = build_oss_auth_headers(
                "DELETE", object_key, ak_id, ak_secret, bucket=bucket, subresource=sub
            )
            sess.delete(
                oss_public_url(object_key, bucket=bucket, endpoint=endpoint, query=sub),
                headers=abort_headers,
                timeout=(10, 20),
            )
        except Exception:
            pass
        raise


def enrich_manifest_with_installer_metadata(
    manifest_path: Path,
    *,
    binaries: list[Path],
    bucket: str = DEFAULT_OSS_BUCKET,
    endpoint: str = DEFAULT_OSS_ENDPOINT,
    prefix: str = DEFAULT_OSS_PREFIX,
    tag: str = "",
    use_env_proxy: bool = False,
    write_enriched_path: Path | None = None,
) -> tuple[dict[str, Any], bytes]:
    """Ensure `hot-update-manifest.json` carries `installerSha256` and `installerBytes`
    so desktop clients can safely download and execute in-app full installer upgrades."""
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    installer_url = str(manifest.get("installerUrl") or "").strip()
    expected_name = installer_url.rsplit("/", 1)[-1].split("?", 1)[0] if installer_url else ""

    inst_sha = str(manifest.get("installerSha256") or "").strip().lower()
    inst_bytes = int(manifest.get("installerBytes") or 0)

    # Priority 1: local installer binary present in this build/sync directory
    matched_local: Path | None = None
    for fp in binaries:
        if expected_name and fp.name == expected_name:
            matched_local = fp
            break
    if matched_local is None:
        for fp in binaries:
            if fp.name == "UltimateDESIGN-Installer.exe":
                matched_local = fp
                break
    if matched_local is None and not expected_name:
        for fp in binaries:
            if fp.name.lower().endswith(".exe"):
                matched_local = fp
                break

    if matched_local is not None and matched_local.is_file():
        inst_sha = sha256_file(matched_local)
        inst_bytes = matched_local.stat().st_size
        if matched_local.name == "UltimateDESIGN-Installer.exe":
            clean_prefix = prefix.strip().strip("/")
            clean_tag = (tag or str(manifest.get("releaseTag") or "")).strip().strip("/")
            manifest["installerUrl"] = oss_public_url(
                f"{clean_prefix}/UltimateDESIGN-Installer.exe",
                bucket=bucket,
                endpoint=endpoint,
            )
            if clean_tag:
                manifest["installerMirrors"] = [
                    f"https://github.com/Chain813/ultimate-design/releases/download/{clean_tag}/UltimateDESIGN-Installer.exe"
                ]
    elif expected_name and (not re.fullmatch(r"[a-f0-9]{64}", inst_sha) or inst_bytes <= 0):
        # Priority 2 (hot-only release): preserve existing installer metadata from live OSS HEAD
        clean_prefix = prefix.strip().strip("/")
        clean_tag = (tag or str(manifest.get("releaseTag") or "")).strip().strip("/")
        if clean_tag:
            remote = head_remote_object(
                f"{clean_prefix}/{clean_tag}/{expected_name}",
                bucket=bucket,
                endpoint=endpoint,
                use_env_proxy=use_env_proxy,
            )
            if not remote:
                # CAS releases publish a shared root online installer instead of a per-tag NSIS Setup .exe
                remote = head_remote_object(
                    f"{clean_prefix}/UltimateDESIGN-Installer.exe",
                    bucket=bucket,
                    endpoint=endpoint,
                    use_env_proxy=use_env_proxy,
                )
                if remote:
                    manifest["installerUrl"] = oss_public_url(
                        f"{clean_prefix}/UltimateDESIGN-Installer.exe",
                        bucket=bucket,
                        endpoint=endpoint,
                    )
                    manifest["installerMirrors"] = [
                        f"https://github.com/Chain813/ultimate-design/releases/download/{clean_tag}/UltimateDESIGN-Installer.exe"
                    ]
            if remote:
                if re.fullmatch(r"[a-f0-9]{64}", remote.get("sha256", "")):
                    inst_sha = remote["sha256"]
                if int(remote.get("size") or 0) > 0:
                    inst_bytes = int(remote["size"])

    if re.fullmatch(r"[a-f0-9]{64}", inst_sha):
        manifest["installerSha256"] = inst_sha
    if inst_bytes > 0:
        manifest["installerBytes"] = inst_bytes

    payload_bytes = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    if write_enriched_path is not None:
        write_enriched_path.parent.mkdir(parents=True, exist_ok=True)
        write_enriched_path.write_bytes(payload_bytes)
    return manifest, payload_bytes


def sync_release_directory(
    *,
    tag: str,
    artifacts_dir: Path,
    bucket: str = DEFAULT_OSS_BUCKET,
    endpoint: str = DEFAULT_OSS_ENDPOINT,
    prefix: str = DEFAULT_OSS_PREFIX,
    ak_id: str = "",
    ak_secret: str = "",
    force: bool = False,
    workers: int = 4,
    use_env_proxy: bool = False,
    skip_latest_manifest: bool = False,
    write_enriched_manifest: Path | None = None,
) -> dict[str, Any]:
    if not tag.strip():
        raise ValueError("Missing release tag (e.g. v7.4.0)")
    clean_tag = tag.strip().strip("/")
    clean_prefix = prefix.strip().strip("/")
    binaries, manifest_path = discover_release_files(artifacts_dir)
    if not binaries and manifest_path is None:
        raise RuntimeError(f"No release artifacts found under {artifacts_dir}")

    if not ak_id or not ak_secret:
        raise RuntimeError("Missing OSS_ACCESS_KEY_ID / OSS_ACCESS_KEY_SECRET environment variables")

    uploaded: list[str] = []
    skipped: list[str] = []

    # Step 1: Upload binaries FIRST
    for fp in binaries:
        obj_key = (
            f"{clean_prefix}/UltimateDESIGN-Installer.exe"
            if fp.name == "UltimateDESIGN-Installer.exe"
            else f"{clean_prefix}/{clean_tag}/{fp.name}"
        )
        local_size = fp.stat().st_size
        local_sha = sha256_file(fp)
        existing = None if force else head_remote_object(
            obj_key, bucket=bucket, endpoint=endpoint, use_env_proxy=use_env_proxy
        )
        if existing and existing["size"] == local_size and (not existing["sha256"] or existing["sha256"] == local_sha):
            _log(f"[OSS] SKIP (already synced): {obj_key} ({local_size / 1024 / 1024:.2f} MB)")
            skipped.append(obj_key)
            continue

        _log(f"[OSS] UPLOAD: {fp.name} -> {obj_key} ({local_size / 1024 / 1024:.2f} MB)")
        if local_size >= MULTIPART_THRESHOLD_BYTES:
            put_multipart_file(
                fp,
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
                fp,
                obj_key,
                ak_id=ak_id,
                ak_secret=ak_secret,
                bucket=bucket,
                endpoint=endpoint,
                file_sha256=local_sha,
                use_env_proxy=use_env_proxy,
            )
        # Step 2: HEAD verify
        verify = head_remote_object(obj_key, bucket=bucket, endpoint=endpoint, use_env_proxy=use_env_proxy)
        if not verify or verify["size"] != local_size:
            raise RuntimeError(f"Post-upload HEAD verification failed for {obj_key}: {verify}")
        uploaded.append(obj_key)

    # Step 3: Upload manifest LAST (enriched with installerSha256 + installerBytes) + detached Ed25519 .sig
    if manifest_path is not None:
        _enriched_obj, enriched_bytes = enrich_manifest_with_installer_metadata(
            manifest_path,
            binaries=binaries,
            bucket=bucket,
            endpoint=endpoint,
            prefix=clean_prefix,
            tag=clean_tag,
            use_env_proxy=use_env_proxy,
            write_enriched_path=write_enriched_manifest,
        )
        enriched_tmp = Path(tempfile.mkdtemp(prefix="ud-oss-manifest-")) / "hot-update-manifest.json"
        try:
            enriched_tmp.write_bytes(enriched_bytes)
            manifest_sha = sha256_file(enriched_tmp)
            sig_tmp: Path | None = None
            if os.environ.get(DEFAULT_KEY_ENV, "").strip():
                sig_tmp = sign_manifest_file(enriched_tmp, key_env=DEFAULT_KEY_ENV)
                if write_enriched_manifest is not None:
                    enriched_sig_out = write_enriched_manifest.with_name(
                        f"{write_enriched_manifest.name}.sig"
                    )
                    enriched_sig_out.write_bytes(sig_tmp.read_bytes())
                    _log(f"[OSS] Wrote signed manifest sidecar -> {enriched_sig_out}")
            else:
                existing_sig = manifest_path.with_name(f"{manifest_path.name}.sig")
                if existing_sig.is_file() and manifest_path.read_bytes() == enriched_bytes:
                    verify_manifest_file(enriched_tmp, sig_path=existing_sig)
                    sig_tmp = existing_sig

            manifest_keys = [f"{clean_prefix}/{clean_tag}/hot-update-manifest.json"]
            if not skip_latest_manifest:
                manifest_keys.append(f"{clean_prefix}/hot-update-manifest.json")
            for m_key in manifest_keys:
                _log(f"[OSS] UPLOAD MANIFEST: {m_key}")
                put_small_file(
                    enriched_tmp,
                    m_key,
                    ak_id=ak_id,
                    ak_secret=ak_secret,
                    bucket=bucket,
                    endpoint=endpoint,
                    file_sha256=manifest_sha,
                    use_env_proxy=use_env_proxy,
                )
                uploaded.append(m_key)
                if sig_tmp is not None and sig_tmp.is_file():
                    sig_key = f"{m_key}.sig"
                    _log(f"[OSS] UPLOAD MANIFEST SIG: {sig_key}")
                    put_small_file(
                        sig_tmp,
                        sig_key,
                        ak_id=ak_id,
                        ak_secret=ak_secret,
                        bucket=bucket,
                        endpoint=endpoint,
                        file_sha256=sha256_file(sig_tmp),
                        use_env_proxy=use_env_proxy,
                    )
                    uploaded.append(sig_key)
        finally:
            shutil.rmtree(enriched_tmp.parent, ignore_errors=True)

    return {
        "tag": clean_tag,
        "bucket": bucket,
        "endpoint": endpoint,
        "uploaded": uploaded,
        "skipped": skipped,
        "manifestUrl": oss_public_url(f"{clean_prefix}/hot-update-manifest.json", bucket=bucket, endpoint=endpoint),
    }


def _parse_semver_tag(tag: str) -> tuple[int, int, int, str]:
    m = re.match(r"^v?(\d+)\.(\d+)\.(\d+)", tag.strip())
    if not m:
        return (-1, -1, -1, tag.strip())
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)), tag.strip())


def list_oss_objects(
    prefix: str,
    *,
    ak_id: str,
    ak_secret: str,
    bucket: str = DEFAULT_OSS_BUCKET,
    endpoint: str = DEFAULT_OSS_ENDPOINT,
    use_env_proxy: bool = False,
) -> list[dict[str, Any]]:
    """List objects strictly under `prefix` using Aliyun OSS ListObjectsV2."""
    clean_prefix = prefix.lstrip("/")
    if not clean_prefix:
        raise ValueError("Refusing to list OSS bucket root with empty prefix")
    sess = _make_session(use_env_proxy=use_env_proxy)
    objects: list[dict[str, Any]] = []
    continuation_token = ""
    while True:
        query = f"list-type=2&max-keys=1000&prefix={quote(clean_prefix, safe='')}"
        if continuation_token:
            query += f"&continuation-token={quote(continuation_token, safe='')}"
        headers = build_oss_auth_headers("GET", "", ak_id, ak_secret, bucket=bucket)
        url = f"https://{bucket}.{endpoint}/?{query}"
        resp = sess.get(url, headers=headers, timeout=(10, 30))
        if resp.status_code != 200:
            raise RuntimeError(f"OSS ListObjectsV2 HTTP {resp.status_code}: {resp.text[:300]}")
        root = ET.fromstring(resp.text)
        for item in root.findall(".//{*}Contents"):
            key_el = item.find("{*}Key")
            size_el = item.find("{*}Size")
            if key_el is None or not key_el.text:
                continue
            size_val = int(size_el.text) if size_el is not None and size_el.text and size_el.text.isdigit() else 0
            objects.append({"key": key_el.text, "size": size_val})
        trunc_el = root.find(".//{*}IsTruncated")
        is_trunc = trunc_el is not None and str(trunc_el.text or "").strip().lower() == "true"
        if not is_trunc:
            break
        tok_el = root.find(".//{*}NextContinuationToken")
        continuation_token = str(tok_el.text or "").strip() if tok_el is not None else ""
        if not continuation_token:
            break
    return objects


def delete_oss_object(
    object_key: str,
    *,
    ak_id: str,
    ak_secret: str,
    bucket: str = DEFAULT_OSS_BUCKET,
    endpoint: str = DEFAULT_OSS_ENDPOINT,
    use_env_proxy: bool = False,
    max_retries: int = 3,
) -> None:
    key_clean = object_key.lstrip("/")
    if not key_clean or key_clean.endswith("/"):
        raise ValueError(f"Invalid OSS object key for deletion: {object_key!r}")
    url = oss_public_url(key_clean, bucket=bucket, endpoint=endpoint)
    last_err: Exception | None = None
    for attempt in range(1, max_retries + 1):
        headers = build_oss_auth_headers("DELETE", key_clean, ak_id, ak_secret, bucket=bucket)
        sess = _make_session(use_env_proxy=use_env_proxy)
        try:
            resp = sess.delete(url, headers=headers, timeout=(10, 30))
            if resp.status_code in (200, 204, 404):
                return
            raise RuntimeError(f"OSS DELETE HTTP {resp.status_code}: {resp.text[:300]}")
        except Exception as exc:
            last_err = exc
            if attempt < max_retries:
                time.sleep(min(5.0, 1.5 * attempt))
    raise RuntimeError(f"Failed to delete {key_clean} after {max_retries} attempts: {last_err}")


def select_keys_to_prune(
    *,
    objects: list[dict[str, Any]],
    prefix: str,
    current_tag: str,
    keep_versions: int = 1,
    active_installer_key: str = "",
    active_hot_bundle_key: str = "",
) -> list[dict[str, Any]]:
    """Select obsolete OSS release keys to delete while keeping `keep_versions` latest tags
    and never touching root manifests or active live assets."""
    clean_prefix = prefix.strip().strip("/")
    clean_tag = current_tag.strip().strip("/")
    if not clean_prefix or not clean_tag:
        raise ValueError("prefix and current_tag must be non-empty")
    keep_n = max(1, int(keep_versions))

    protected = {
        f"{clean_prefix}/hot-update-manifest.json",
        f"{clean_prefix}/hot-update-manifest.json.sig",
        f"{clean_prefix}/{clean_tag}/hot-update-manifest.json",
        f"{clean_prefix}/{clean_tag}/hot-update-manifest.json.sig",
        f"{clean_prefix}/{clean_tag}/channel-stable.json.sig",
    }
    if active_installer_key:
        protected.add(active_installer_key.lstrip("/"))
    if active_hot_bundle_key:
        protected.add(active_hot_bundle_key.lstrip("/"))

    prefix_slash = f"{clean_prefix}/"
    scoped: list[tuple[str, str, dict[str, Any]]] = []
    other_tags: set[str] = set()
    for obj in objects:
        key = str(obj.get("key") or "").lstrip("/")
        if not key.startswith(prefix_slash) or key.endswith("/"):
            continue
        rel = key[len(prefix_slash):]
        if "/" not in rel:
            # Root-level file under prefix (e.g. releases/hot-update-manifest.json) -> always keep
            continue
        tag_seg, remainder = rel.split("/", 1)
        if tag_seg in {"runtime", "cas"}:
            # Decoupled runtime packs & CAS content-addressed layers are managed by runtime_pack.py / cas_pack.py
            continue
        scoped.append((tag_seg, remainder, {"key": key, "size": int(obj.get("size") or 0)}))
        if tag_seg != clean_tag:
            other_tags.add(tag_seg)

    keep_tags = {clean_tag}
    if keep_n > 1:
        extra_keep = sorted(other_tags, key=_parse_semver_tag, reverse=True)[: keep_n - 1]
        keep_tags.update(extra_keep)

    current_tag_prefix = f"{clean_prefix}/{clean_tag}/"
    active_hot_clean = active_hot_bundle_key.lstrip("/")
    prune_superseded_hot_zips = bool(
        active_hot_clean and active_hot_clean.startswith(current_tag_prefix)
    )

    to_delete: list[dict[str, Any]] = []
    for tag_seg, remainder, item in scoped:
        key = item["key"]
        if key in protected:
            continue
        if tag_seg not in keep_tags:
            to_delete.append(item)
            continue
        if (
            tag_seg == clean_tag
            and prune_superseded_hot_zips
            and "/" not in remainder
            and remainder.startswith("UltimateDESIGN-HotUpdate-")
            and remainder.endswith(".zip")
            and key != active_hot_clean
        ):
            to_delete.append(item)
    return sorted(to_delete, key=lambda x: x["key"])


def _oss_key_from_public_url(url: str, *, bucket: str, endpoint: str) -> str:
    expected_host = f"https://{bucket}.{endpoint}/"
    cleaned = str(url or "").strip()
    if cleaned.startswith(expected_host):
        return cleaned[len(expected_host):].split("?", 1)[0].lstrip("/")
    return ""


def prune_old_oss_releases(
    *,
    current_tag: str,
    keep_versions: int = 1,
    bucket: str = DEFAULT_OSS_BUCKET,
    endpoint: str = DEFAULT_OSS_ENDPOINT,
    prefix: str = DEFAULT_OSS_PREFIX,
    ak_id: str = "",
    ak_secret: str = "",
    use_env_proxy: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Safely delete obsolete release versions under `<prefix>/` ONLY AFTER verifying
    that `<prefix>/hot-update-manifest.json` points to `current_tag` and its live OSS
    installer & hot-bundle assets return HTTP 200."""
    clean_prefix = prefix.strip().strip("/")
    clean_tag = current_tag.strip().strip("/")
    if not ak_id or not ak_secret:
        raise RuntimeError("Missing OSS_ACCESS_KEY_ID / OSS_ACCESS_KEY_SECRET for pruning")

    sess = _make_session(use_env_proxy=use_env_proxy)
    feed_url = oss_public_url(f"{clean_prefix}/hot-update-manifest.json", bucket=bucket, endpoint=endpoint)
    resp = sess.get(feed_url, timeout=(8, 15))
    if resp.status_code != 200:
        reason = f"live manifest unavailable (HTTP {resp.status_code})"
        _log(f"[OSS] PRUNE SKIPPED: {reason}")
        return {"skipped": True, "reason": reason, "deleted": [], "freedBytes": 0}
    manifest = resp.json()
    live_tag = str(manifest.get("releaseTag") or "").strip()
    if live_tag != clean_tag:
        reason = f"live manifest releaseTag={live_tag!r} != current_tag={clean_tag!r}"
        _log(f"[OSS] PRUNE SKIPPED: {reason}")
        return {"skipped": True, "reason": reason, "deleted": [], "freedBytes": 0}

    installer_url = str(manifest.get("installerUrl") or "").strip()
    hot_url = str(manifest.get("hotBundleUrl") or "").strip()
    active_installer_key = _oss_key_from_public_url(installer_url, bucket=bucket, endpoint=endpoint)
    active_hot_key = _oss_key_from_public_url(hot_url, bucket=bucket, endpoint=endpoint)
    expected_tag_prefix = f"{clean_prefix}/{clean_tag}/"
    valid_root_installer = f"{clean_prefix}/UltimateDESIGN-Installer.exe"
    if not (active_installer_key.startswith(expected_tag_prefix) or active_installer_key == valid_root_installer):
        reason = f"installerUrl does not point to {expected_tag_prefix} or {valid_root_installer}: {installer_url!r}"
        _log(f"[OSS] PRUNE SKIPPED: {reason}")
        return {"skipped": True, "reason": reason, "deleted": [], "freedBytes": 0}

    inst_head = head_remote_object(active_installer_key, bucket=bucket, endpoint=endpoint, use_env_proxy=use_env_proxy)
    if not inst_head or inst_head["size"] <= 0:
        reason = f"active installer HEAD failed for {active_installer_key}"
        _log(f"[OSS] PRUNE SKIPPED: {reason}")
        return {"skipped": True, "reason": reason, "deleted": [], "freedBytes": 0}

    if active_hot_key:
        hot_head = head_remote_object(active_hot_key, bucket=bucket, endpoint=endpoint, use_env_proxy=use_env_proxy)
        if not hot_head or hot_head["size"] <= 0:
            reason = f"active hot bundle HEAD failed for {active_hot_key}"
            _log(f"[OSS] PRUNE SKIPPED: {reason}")
            return {"skipped": True, "reason": reason, "deleted": [], "freedBytes": 0}

    objects = list_oss_objects(
        f"{clean_prefix}/",
        ak_id=ak_id,
        ak_secret=ak_secret,
        bucket=bucket,
        endpoint=endpoint,
        use_env_proxy=use_env_proxy,
    )
    candidates = select_keys_to_prune(
        objects=objects,
        prefix=clean_prefix,
        current_tag=clean_tag,
        keep_versions=keep_versions,
        active_installer_key=active_installer_key,
        active_hot_bundle_key=active_hot_key,
    )

    deleted: list[str] = []
    freed_bytes = 0
    for item in candidates:
        key = item["key"]
        size = int(item["size"])
        if dry_run:
            _log(f"[OSS] PRUNE (dry-run): would delete {key} ({size / 1024 / 1024:.2f} MB)")
        else:
            _log(f"[OSS] PRUNE DELETE: {key} ({size / 1024 / 1024:.2f} MB)")
            delete_oss_object(
                key,
                ak_id=ak_id,
                ak_secret=ak_secret,
                bucket=bucket,
                endpoint=endpoint,
                use_env_proxy=use_env_proxy,
            )
        deleted.append(key)
        freed_bytes += size

    _log(
        f"[OSS] PRUNE COMPLETE: {'would remove' if dry_run else 'removed'} {len(deleted)} object(s), "
        f"freed {freed_bytes / 1024 / 1024:.2f} MB (kept latest {max(1, int(keep_versions))} version(s): {clean_tag})"
    )
    return {
        "skipped": False,
        "dryRun": dry_run,
        "keptTag": clean_tag,
        "keepVersions": max(1, int(keep_versions)),
        "deleted": deleted,
        "freedBytes": freed_bytes,
    }


def check_live_oss_release(
    *,
    tag: str,
    bucket: str = DEFAULT_OSS_BUCKET,
    endpoint: str = DEFAULT_OSS_ENDPOINT,
    prefix: str = DEFAULT_OSS_PREFIX,
    use_env_proxy: bool = False,
) -> int:
    clean_prefix = prefix.strip().strip("/")
    feed_key = f"{clean_prefix}/hot-update-manifest.json"
    feed_url = oss_public_url(feed_key, bucket=bucket, endpoint=endpoint)
    sess = _make_session(use_env_proxy=use_env_proxy)
    r = sess.get(feed_url, timeout=(8, 15))
    if r.status_code != 200:
        _log(f"[CHECK] Manifest NOT live at {feed_url} (HTTP {r.status_code})")
        return 1
    manifest = r.json()
    _log(
        f"[CHECK] Manifest OK: version={manifest.get('version')} "
        f"bundleVersion={manifest.get('bundleVersion')} minShellVersion={manifest.get('minShellVersion')}"
    )
    ok = True
    for field in ("hotBundleUrl", "installerUrl"):
        u = str(manifest.get(field) or "").strip()
        if not u:
            continue
        hr = sess.head(u, timeout=(8, 15), allow_redirects=True)
        cl = hr.headers.get("Content-Length", "?")
        remote_sha = str(hr.headers.get("x-oss-meta-sha256") or "").strip().lower()
        status_str = "OK" if hr.status_code == 200 else "FAIL"
        _log(f"[CHECK] {status_str} {field}: HTTP {hr.status_code} ({cl} B) -> {u}")
        if hr.status_code != 200:
            ok = False
        if field == "installerUrl" and hr.status_code == 200:
            exp_sha = str(manifest.get("installerSha256") or "").strip().lower()
            exp_bytes = int(manifest.get("installerBytes") or 0)
            if exp_sha and remote_sha and exp_sha != remote_sha:
                _log(f"[CHECK] FAIL installerSha256 mismatch: manifest={exp_sha[:12]} remote={remote_sha[:12]}")
                ok = False
            elif exp_sha:
                _log(f"[CHECK] OK installerSha256: {exp_sha[:12]}... ({exp_bytes} B)")
            if exp_bytes > 0 and cl.isdigit() and int(cl) != exp_bytes:
                _log(f"[CHECK] FAIL installerBytes mismatch: manifest={exp_bytes} remote={cl}")
                ok = False
    return 0 if ok else 1


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass

    parser = argparse.ArgumentParser(description="Sync UltimateDESIGN release artifacts to Aliyun OSS (China direct mirror)")
    parser.add_argument("--tag", required=True, help="Release tag (e.g. v7.4.0)")
    parser.add_argument("--dir", default="", help="Local directory containing release artifacts")
    parser.add_argument("--from-gh-release", default="", help="Download assets from GitHub Release tag via `gh` then sync")
    parser.add_argument("--from-gh-run", default="", help="Download assets from GitHub Actions run ID via `gh` then sync")
    parser.add_argument("--bucket", default=os.environ.get("OSS_BUCKET", DEFAULT_OSS_BUCKET))
    parser.add_argument("--endpoint", default=os.environ.get("OSS_ENDPOINT", DEFAULT_OSS_ENDPOINT))
    parser.add_argument("--prefix", default=os.environ.get("OSS_RELEASE_PREFIX", DEFAULT_OSS_PREFIX))
    parser.add_argument("--workers", type=int, default=4, help="Concurrent multipart upload workers (default: 4)")
    parser.add_argument("--force", action="store_true", help="Re-upload even when remote size & SHA-256 already match")
    parser.add_argument("--skip-latest-manifest", action="store_true", help="Upload only versioned manifest, do not update latest feed pointer")
    parser.add_argument(
        "--prune-old-versions",
        action="store_true",
        help="After uploading & verifying live manifest/binaries, delete older release folders and superseded hot zips under <prefix>/",
    )
    parser.add_argument(
        "--keep-versions",
        type=int,
        default=1,
        help="Number of latest release versions to keep in OSS when --prune-old-versions is enabled (default: 1)",
    )
    parser.add_argument("--prune-dry-run", action="store_true", help="Log which old OSS objects would be pruned without deleting them")
    parser.add_argument(
        "--write-enriched-manifest",
        default="",
        help="Optional local path to save the enriched hot-update-manifest.json (with installerSha256 & installerBytes)",
    )
    parser.add_argument("--use-env-proxy", action="store_true", help="Respect HTTP(S)_PROXY env vars (default: direct domestic upload)")
    parser.add_argument("--check-only", action="store_true", help="Audit live OSS manifest & binary URLs without credentials")
    args = parser.parse_args()

    if args.check_only:
        return check_live_oss_release(
            tag=args.tag,
            bucket=args.bucket,
            endpoint=args.endpoint,
            prefix=args.prefix,
            use_env_proxy=args.use_env_proxy,
        )

    ak_id = os.environ.get("OSS_ACCESS_KEY_ID", "").strip()
    ak_secret = os.environ.get("OSS_ACCESS_KEY_SECRET", "").strip()

    tmp_dir: Path | None = None
    try:
        if args.dir:
            src_dir = Path(args.dir).resolve()
        elif args.from_gh_release:
            tmp_dir = Path(tempfile.mkdtemp(prefix="ud-oss-sync-rel-"))
            _log(f"[OSS] Downloading GitHub Release {args.from_gh_release} assets via gh...")
            subprocess.run(
                ["gh", "release", "download", args.from_gh_release, "--dir", str(tmp_dir)],
                check=True,
            )
            src_dir = tmp_dir
        elif args.from_gh_run:
            tmp_dir = Path(tempfile.mkdtemp(prefix="ud-oss-sync-run-"))
            _log(f"[OSS] Downloading GitHub Actions run {args.from_gh_run} artifacts via gh...")
            subprocess.run(
                ["gh", "run", "download", args.from_gh_run, "--dir", str(tmp_dir)],
                check=True,
            )
            src_dir = tmp_dir
        else:
            raise SystemExit("Specify one of --dir, --from-gh-release, --from-gh-run, or --check-only")

        summary = sync_release_directory(
            tag=args.tag,
            artifacts_dir=src_dir,
            bucket=args.bucket,
            endpoint=args.endpoint,
            prefix=args.prefix,
            ak_id=ak_id,
            ak_secret=ak_secret,
            force=args.force,
            workers=args.workers,
            use_env_proxy=args.use_env_proxy,
            skip_latest_manifest=args.skip_latest_manifest,
            write_enriched_manifest=Path(args.write_enriched_manifest).resolve()
            if args.write_enriched_manifest
            else None,
        )
        if args.prune_old_versions:
            summary["prune"] = prune_old_oss_releases(
                current_tag=args.tag,
                keep_versions=args.keep_versions,
                bucket=args.bucket,
                endpoint=args.endpoint,
                prefix=args.prefix,
                ak_id=ak_id,
                ak_secret=ak_secret,
                use_env_proxy=args.use_env_proxy,
                dry_run=args.prune_dry_run,
            )
        _log(f"[OSS] DONE: {json.dumps(summary, ensure_ascii=False)}")
        return 0
    finally:
        if tmp_dir and tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
