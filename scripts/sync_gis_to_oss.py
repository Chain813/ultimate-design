"""Sync 34 China provincial OSM SHP archives + catalog.json to Aliyun OSS (`geodatachain`).

Zero third-party OSS SDK required (uses stdlib HMAC-SHA1 + requests).
Reads credentials strictly from environment variables:
  OSS_ACCESS_KEY_ID
  OSS_ACCESS_KEY_SECRET

Usage:
  # Dry-run check existing objects in OSS:
  python scripts/sync_gis_to_oss.py --check-only

  # Download & verify all 34 provinces + catalog.json locally (e.g. for console upload):
  python scripts/sync_gis_to_oss.py --download-only --all --workers 2 --range-conns 8

  # Sync a single province first (e.g. macau 3.7 MB) to verify:
  python scripts/sync_gis_to_oss.py --provinces macau

  # Sync all 34 provinces (skips already-uploaded files with matching size):
  python scripts/sync_gis_to_oss.py --all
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
import shutil
import sys
import threading
import time
from typing import Any
import zipfile

import requests
from requests.adapters import HTTPAdapter

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.engines.china_gis_catalog import (  # noqa: E402
    CHINA_OSM_PROVINCES,
    DEFAULT_RELEASE_TAG,
    DEFAULT_SNAPSHOT_MONTH,
    GITHUB_CATALOG_RAW_URL,
    USER_AGENT,
    ProvinceOsmEntry,
    resolve_province_selection,
)

OSS_BUCKET = os.environ.get("OSS_BUCKET", "geodatachain").strip()
OSS_ENDPOINT = os.environ.get("OSS_ENDPOINT", "oss-cn-beijing.aliyuncs.com").strip()
OSS_PREFIX = os.environ.get("OSS_PREFIX", "gis-data").strip().strip("/")
_PRINT_LOCK = threading.Lock()


def _log(msg: str) -> None:
    with _PRINT_LOCK:
        print(msg, flush=True)


def _oss_auth_headers(
    method: str,
    object_key: str,
    ak_id: str,
    ak_secret: str,
    content_type: str = "application/octet-stream",
) -> dict[str, str]:
    date_str = formatdate(usegmt=True)
    canonical_resource = f"/{OSS_BUCKET}/{object_key.lstrip('/')}"
    string_to_sign = f"{method}\n\n{content_type}\n{date_str}\n{canonical_resource}"
    sig = base64.b64encode(
        hmac.new(ak_secret.encode("utf-8"), string_to_sign.encode("utf-8"), hashlib.sha1).digest()
    ).decode("ascii")
    return {
        "Date": date_str,
        "Content-Type": content_type,
        "Authorization": f"OSS {ak_id}:{sig}",
    }


def _oss_public_url(object_key: str) -> str:
    return f"https://{OSS_BUCKET}.{OSS_ENDPOINT}/{object_key.lstrip('/')}"


def _oss_head_size(object_key: str) -> int | None:
    s = requests.Session()
    s.trust_env = False  # Always hit Aliyun Beijing directly
    try:
        r = s.head(_oss_public_url(object_key), timeout=(6, 10))
        if r.status_code == 200:
            cl = r.headers.get("Content-Length")
            return int(cl) if cl and cl.isdigit() else 0
    except Exception:
        pass
    return None


def _oss_put_file(
    local_path: Path,
    object_key: str,
    ak_id: str,
    ak_secret: str,
    content_type: str = "application/octet-stream",
    max_retries: int = 3,
) -> None:
    file_size = local_path.stat().st_size
    last_err: Exception | None = None
    for attempt in range(1, max(1, max_retries) + 1):
        headers = _oss_auth_headers("PUT", object_key, ak_id, ak_secret, content_type=content_type)
        headers["Content-Length"] = str(file_size)
        s = requests.Session()
        s.trust_env = False  # Direct domestic upload to Aliyun Beijing
        try:
            with local_path.open("rb") as fh:
                r = s.put(_oss_public_url(object_key), data=fh, headers=headers, timeout=(15, 600))
            if r.status_code in (200, 201):
                return
            raise RuntimeError(f"OSS PUT failed ({r.status_code}): {r.text[:300]}")
        except Exception as exc:
            last_err = exc
            if attempt < max_retries:
                time.sleep(2.0 * attempt)
        finally:
            s.close()
    raise RuntimeError(f"OSS PUT failed after {max_retries} attempts for {object_key}: {last_err}")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _fetch_upstream_manifest() -> dict[str, dict[str, Any]]:
    try:
        r = requests.get(GITHUB_CATALOG_RAW_URL, headers={"User-Agent": USER_AGENT}, timeout=12)
        if r.status_code == 200:
            data = r.json()
            out: dict[str, dict[str, Any]] = {}
            for item in data.get("provinces") or []:
                if isinstance(item, dict) and item.get("id"):
                    out[str(item["id"])] = item
            return out
    except Exception as exc:
        _log(f"WARN: Unable to fetch upstream manifest ({exc}); falling back to CRC validation.")
    return {}


def _validate_zip_file(
    path: Path,
    *,
    expected_size: int | None = None,
    expected_sha256: str | None = None,
) -> tuple[bool, str, int]:
    if not path.is_file():
        return False, "", 0
    sz = path.stat().st_size
    if sz <= 1024:
        return False, "", sz
    if expected_size and sz != expected_size:
        return False, "", sz
    sha = _sha256_file(path)
    if expected_sha256 and sha.lower() != expected_sha256.lower():
        return False, "", sz
    try:
        with zipfile.ZipFile(path, "r") as zf:
            if not any(n.lower().endswith(".shp") for n in zf.namelist()):
                return False, "", sz
            if not expected_sha256 and zf.testzip() is not None:
                return False, "", sz
    except Exception:
        return False, "", sz
    return True, sha, sz


def _new_pooled_session(pool_size: int) -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": USER_AGENT})
    adapter = HTTPAdapter(pool_connections=max(4, pool_size), pool_maxsize=max(4, pool_size))
    s.mount("https://", adapter)
    s.mount("http://", adapter)
    return s


def _download_segmented(
    url: str,
    dest: Path,
    *,
    total_size: int,
    expected_sha256: str | None,
    conns: int,
    conn_sem: threading.Semaphore,
    chunk_bytes: int = 4 * 1024 * 1024,
) -> tuple[str, int] | None:
    parts_dir = dest.parent / f".{dest.stem}.parts"
    parts_dir.mkdir(parents=True, exist_ok=True)
    ranges = [(st, min(total_size - 1, st + chunk_bytes - 1)) for st in range(0, total_size, chunk_bytes)]

    url_lock = threading.Lock()
    session = _new_pooled_session(conns + 2)
    head_r = session.head(url, allow_redirects=True, timeout=(15, 20))
    if head_r.status_code >= 400:
        return None
    accept_ranges = str(head_r.headers.get("Accept-Ranges") or "").lower()
    if accept_ranges == "none":
        return None
    state = {"final_url": head_r.url}

    def _refresh_url() -> str:
        with url_lock:
            rr = session.head(url, allow_redirects=True, timeout=(15, 20))
            state["final_url"] = rr.url
            return state["final_url"]

    def _fetch_part(idx: int) -> Path:
        st, en = ranges[idx]
        expected_len = en - st + 1
        part_file = parts_dir / f"part_{idx:05d}"
        if part_file.is_file() and part_file.stat().st_size == expected_len:
            return part_file

        last_exc: Exception | None = None
        for attempt in range(1, 6):
            target_url = state["final_url"]
            with conn_sem:
                try:
                    resp = session.get(target_url, headers={"Range": f"bytes={st}-{en}"}, timeout=(15, 45))
                    if resp.status_code in (401, 403):
                        target_url = _refresh_url()
                        resp = session.get(target_url, headers={"Range": f"bytes={st}-{en}"}, timeout=(15, 45))
                    if resp.status_code != 206 or len(resp.content) != expected_len:
                        raise IOError(f"part {idx} status={resp.status_code} len={len(resp.content)}/{expected_len}")
                    tmp_p = parts_dir / f"part_{idx:05d}.tmp"
                    tmp_p.write_bytes(resp.content)
                    tmp_p.replace(part_file)
                    return part_file
                except Exception as exc:
                    last_exc = exc
            if attempt < 5:
                time.sleep(min(6.0, 0.8 * attempt))
        raise RuntimeError(f"Segmented chunk {idx} failed for {dest.name}: {last_exc}")

    try:
        with ThreadPoolExecutor(max_workers=max(1, conns)) as pool:
            futs = [pool.submit(_fetch_part, i) for i in range(len(ranges))]
            for fut in as_completed(futs):
                fut.result()

        tmp = dest.with_suffix(dest.suffix + ".part")
        with tmp.open("wb") as out_fh:
            for idx in range(len(ranges)):
                part_file = parts_dir / f"part_{idx:05d}"
                with part_file.open("rb") as in_fh:
                    shutil.copyfileobj(in_fh, out_fh, length=1024 * 1024)

        ok, sha, sz = _validate_zip_file(tmp, expected_size=total_size, expected_sha256=expected_sha256)
        if not ok:
            tmp.unlink(missing_ok=True)
            raise ValueError(f"ZIP/SHA-256 verification failed after assembly for {dest.name}")
        tmp.replace(dest)
        shutil.rmtree(parts_dir, ignore_errors=True)
        return sha, sz
    finally:
        session.close()


def _download_upstream(
    url: str,
    dest: Path,
    *,
    expected_size: int | None = None,
    expected_sha256: str | None = None,
    max_retries: int = 5,
    range_conns: int = 1,
    conn_sem: threading.Semaphore | None = None,
) -> tuple[str, int]:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if range_conns > 1 and expected_size and expected_size >= 16 * 1024 * 1024:
        sem = conn_sem or threading.Semaphore(range_conns)
        seg_res = _download_segmented(
            url,
            dest,
            total_size=expected_size,
            expected_sha256=expected_sha256,
            conns=range_conns,
            conn_sem=sem,
        )
        if seg_res is not None:
            return seg_res

    tmp = dest.with_suffix(dest.suffix + ".part")
    last_err: Exception | None = None

    with requests.Session() as session:
        session.headers.update({"User-Agent": USER_AGENT})
        for attempt in range(1, max(1, max_retries) + 1):
            try:
                existing = tmp.stat().st_size if tmp.exists() else 0
                if expected_size and existing > expected_size:
                    tmp.unlink(missing_ok=True)
                    existing = 0
                headers = {"Range": f"bytes={existing}-"} if existing > 0 else {}
                with session.get(url, headers=headers, stream=True, timeout=(15, 120)) as r:
                    if r.status_code == 416 and expected_size and existing == expected_size:
                        pass
                    else:
                        r.raise_for_status()
                        resumed = r.status_code == 206 and existing > 0
                        mode = "ab" if resumed else "wb"
                        if not resumed:
                            existing = 0
                        rem_hdr = r.headers.get("Content-Length")
                        rem_len = int(rem_hdr) if rem_hdr and rem_hdr.isdigit() else None
                        total_len = (existing + rem_len) if rem_len is not None else expected_size
                        written = existing
                        with tmp.open(mode) as fh:
                            for chunk in r.iter_content(chunk_size=1024 * 1024):
                                if chunk:
                                    fh.write(chunk)
                                    written += len(chunk)
                        if total_len is not None and written < total_len:
                            raise IOError(f"Incomplete download: {written}/{total_len} bytes")

                ok, sha, sz = _validate_zip_file(
                    tmp, expected_size=expected_size, expected_sha256=expected_sha256
                )
                if not ok:
                    tmp.unlink(missing_ok=True)
                    raise ValueError(f"ZIP/SHA-256 verification failed for {dest.name}")
                tmp.replace(dest)
                return sha, sz
            except Exception as exc:
                last_err = exc
                if attempt < max_retries:
                    time.sleep(min(8.0, 1.5 * attempt))

    raise RuntimeError(f"Failed downloading {url} after {max_retries} attempts: {last_err}")


def _sync_single_entry(
    idx: int,
    total: int,
    e: ProvinceOsmEntry,
    *,
    cache_dir: Path,
    source: str,
    download_only: bool,
    force: bool,
    ak_id: str,
    ak_secret: str,
    manifest_item: dict[str, Any] | None,
    range_conns: int,
    conn_sem: threading.Semaphore | None,
) -> dict[str, Any]:
    asset_name = e.github_asset_name(DEFAULT_SNAPSHOT_MONTH)
    obj_key = f"{OSS_PREFIX}/{asset_name}"
    local_zip = cache_dir / asset_name
    exp_size = int(manifest_item["size_bytes"]) if manifest_item and manifest_item.get("size_bytes") else None
    exp_sha = str(manifest_item["sha256"]) if manifest_item and manifest_item.get("sha256") else None
    snap_date = str(manifest_item.get("snapshot_date") or "") if manifest_item else ""

    existing_size = None if (force or download_only) else _oss_head_size(obj_key)
    sha = ""
    size_bytes = exp_size or 0

    size_matches = existing_size is not None and (
        (exp_size is not None and existing_size == exp_size) or (exp_size is None and existing_size > 1024)
    )
    if size_matches:
        _log(f"[{idx}/{total}] SKIP {e.name_zh} ({asset_name}, already in OSS: {existing_size / (1024*1024):.1f} MB)")
        if local_zip.is_file():
            sha = _sha256_file(local_zip)
            size_bytes = local_zip.stat().st_size
        elif exp_sha:
            sha = exp_sha
            size_bytes = existing_size
    else:
        valid_local, local_sha, local_sz = (
            (False, "", 0)
            if force
            else _validate_zip_file(local_zip, expected_size=exp_size, expected_sha256=exp_sha)
        )
        if valid_local:
            sha, size_bytes = local_sha, local_sz
            _log(f"[{idx}/{total}] CACHED {e.name_zh} ({size_bytes / (1024*1024):.1f} MB)")
        else:
            upstream = (
                str(manifest_item.get("github_url") or e.github_mirror_url(DEFAULT_RELEASE_TAG, DEFAULT_SNAPSHOT_MONTH))
                if source == "github" and manifest_item
                else (e.github_mirror_url(DEFAULT_RELEASE_TAG, DEFAULT_SNAPSHOT_MONTH) if source == "github" else e.geofabrik_url)
            )
            _log(f"[{idx}/{total}] Downloading {e.name_zh} from {source} ...")
            t0 = time.perf_counter()
            sha, size_bytes = _download_upstream(
                upstream,
                local_zip,
                expected_size=exp_size if source == "github" else None,
                expected_sha256=exp_sha if source == "github" else None,
                range_conns=range_conns,
                conn_sem=conn_sem,
            )
            _log(
                f"    [{idx}/{total}] Downloaded {e.name_zh}: {size_bytes / (1024*1024):.1f} MB in {time.perf_counter() - t0:.1f}s"
            )

        if not download_only:
            _log(f"[{idx}/{total}] Uploading {asset_name} -> {_oss_public_url(obj_key)} ...")
            t0 = time.perf_counter()
            _oss_put_file(local_zip, obj_key, ak_id, ak_secret, content_type="application/zip")
            dt = max(0.01, time.perf_counter() - t0)
            mb = size_bytes / (1024 * 1024)
            _log(f"    Uploaded {mb:.1f} MB in {dt:.1f}s ({mb / dt:.2f} MB/s)")

    entry_doc: dict[str, Any] = {
        "id": e.id,
        "name_zh": e.name_zh,
        "adcode": e.adcode,
        "cn_url": _oss_public_url(obj_key),
        "github_url": e.github_mirror_url(DEFAULT_RELEASE_TAG, DEFAULT_SNAPSHOT_MONTH),
    }
    if sha:
        entry_doc["sha256"] = sha
    if size_bytes:
        entry_doc["size_bytes"] = size_bytes
    if snap_date:
        entry_doc["snapshot_date"] = snap_date
    return entry_doc


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync China 34-province OSM SHP archives to Aliyun OSS.")
    parser.add_argument("--provinces", nargs="*", help="Province IDs/names to sync (e.g. macau beijing jilin)")
    parser.add_argument("--all", action="store_true", help="Sync all 34 provinces")
    parser.add_argument("--check-only", action="store_true", help="Only check which files exist in OSS")
    parser.add_argument("--download-only", action="store_true", help="Download archives & build catalog.json locally without uploading")
    parser.add_argument("--cache-dir", default=str(ROOT / "tmp_oss_sync"), help="Local staging directory")
    parser.add_argument("--source", choices=("github", "geofabrik"), default="github", help="Upstream source")
    parser.add_argument("--workers", type=int, default=1, help="Concurrent file workers (default: 1)")
    parser.add_argument("--range-conns", type=int, default=1, help="Segmented HTTP Range connections per file (default: 1)")
    parser.add_argument("--max-conns", type=int, default=10, help="Global max concurrent Range connections across workers")
    parser.add_argument("--force", action="store_true", help="Re-download / re-upload even if cached")
    args = parser.parse_args()

    if args.all or args.check_only:
        entries = list(CHINA_OSM_PROVINCES)
    elif args.provinces:
        entries = resolve_province_selection(args.provinces)
    else:
        parser.error("Specify --all, --check-only, or --provinces <ids...>")
        return 2

    if args.check_only:
        present = 0
        for e in entries:
            key = f"{OSS_PREFIX}/{e.github_asset_name(DEFAULT_SNAPSHOT_MONTH)}"
            sz = _oss_head_size(key)
            status = f"OK ({sz / (1024*1024):.1f} MB)" if sz is not None else "MISSING"
            if sz is not None:
                present += 1
            print(f"{e.id:16s} {e.name_zh:10s} -> {status}")
        print(f"\nTotal in OSS: {present}/{len(entries)}")
        return 0

    ak_id = os.environ.get("OSS_ACCESS_KEY_ID", "").strip()
    ak_secret = os.environ.get("OSS_ACCESS_KEY_SECRET", "").strip()
    if not args.download_only and (not ak_id or not ak_secret):
        print("ERROR: Please set OSS_ACCESS_KEY_ID and OSS_ACCESS_KEY_SECRET environment variables.", file=sys.stderr)
        return 1

    cache_dir = Path(args.cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    upstream_manifest = _fetch_upstream_manifest() if args.source == "github" else {}

    workers = max(1, min(8, int(args.workers or 1)))
    range_conns = max(1, min(12, int(args.range_conns or 1)))
    conn_sem = threading.Semaphore(max(range_conns, min(16, int(args.max_conns or 10))))
    results_by_id: dict[str, dict[str, Any]] = {}

    if workers == 1:
        for idx, e in enumerate(entries, 1):
            doc = _sync_single_entry(
                idx,
                len(entries),
                e,
                cache_dir=cache_dir,
                source=args.source,
                download_only=args.download_only,
                force=args.force,
                ak_id=ak_id,
                ak_secret=ak_secret,
                manifest_item=upstream_manifest.get(e.id),
                range_conns=range_conns,
                conn_sem=conn_sem,
            )
            results_by_id[e.id] = doc
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = {
                pool.submit(
                    _sync_single_entry,
                    idx,
                    len(entries),
                    e,
                    cache_dir=cache_dir,
                    source=args.source,
                    download_only=args.download_only,
                    force=args.force,
                    ak_id=ak_id,
                    ak_secret=ak_secret,
                    manifest_item=upstream_manifest.get(e.id),
                    range_conns=range_conns,
                    conn_sem=conn_sem,
                ): e
                for idx, e in enumerate(entries, 1)
            }
            for fut in as_completed(futs):
                e = futs[fut]
                results_by_id[e.id] = fut.result()

    catalog_provinces = [results_by_id[e.id] for e in entries]
    catalog_path = cache_dir / "catalog.json"
    catalog_doc = {
        "release_tag": DEFAULT_RELEASE_TAG,
        "snapshot_month": DEFAULT_SNAPSHOT_MONTH,
        "cn_mirror_base_url": f"https://{OSS_BUCKET}.{OSS_ENDPOINT}/{OSS_PREFIX}",
        "provinces": catalog_provinces,
    }
    catalog_path.write_text(json.dumps(catalog_doc, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.download_only:
        _log(f"\nReady for upload into OSS folder `{OSS_PREFIX}/`: {cache_dir} ({len(catalog_provinces)} provinces)")
    else:
        _oss_put_file(catalog_path, f"{OSS_PREFIX}/catalog.json", ak_id, ak_secret, content_type="application/json")
        _log(f"\nUploaded catalog.json -> {_oss_public_url(f'{OSS_PREFIX}/catalog.json')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
