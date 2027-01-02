"""Sync China GlobalBuildingAtlas 2025 LoD1 GeoParquet tiles to Aliyun OSS (`geodatachain/gba-lod1/`).

Supports resumable segmented HTTP Range download from `data.source.coop` and concurrent
Aliyun OSS Multipart Upload (with `trust_env=False` domestic direct upload).

Usage:
  # Check which core (42 tiles, ~15.6 GB) or all China (65 tiles, ~26.0 GB) tiles exist in OSS:
  python scripts/sync_gba_to_oss.py --check-only --scope core
  python scripts/sync_gba_to_oss.py --check-only --scope all

  # Sync core urban China tiles (42 tiles, ~15.6 GB) or all 65 China tiles (core tiles first):
  python scripts/sync_gba_to_oss.py --scope core
  python scripts/sync_gba_to_oss.py --scope all
"""

from __future__ import annotations

import argparse
import base64
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from email.utils import formatdate
import hashlib
import hmac
import os
from pathlib import Path
import shutil
import sys
import threading
import time
import xml.etree.ElementTree as ET

import requests

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.config.project_locations import _CITIES, _PROVINCES  # noqa: E402
from src.engines.gba_buildings import GBA_BASE_URL, USER_AGENT, gba_tile_names_for_bbox  # noqa: E402

OSS_BUCKET = os.environ.get("OSS_BUCKET", "geodatachain").strip()
OSS_ENDPOINT = os.environ.get("OSS_ENDPOINT", "oss-cn-beijing.aliyuncs.com").strip()
GBA_OSS_PREFIX = os.environ.get("GBA_OSS_PREFIX", "gba-lod1").strip().strip("/")
_PRINT_LOCK = threading.Lock()
_THREAD_LOCAL = threading.local()


def _log(msg: str) -> None:
    with _PRINT_LOCK:
        print(msg, flush=True)


def _get_direct_session() -> requests.Session:
    sess = getattr(_THREAD_LOCAL, "sess", None)
    if sess is None:
        sess = requests.Session()
        sess.trust_env = False
        sess.headers.update({"User-Agent": USER_AGENT})
        _THREAD_LOCAL.sess = sess
    return sess


def compute_china_gba_tiles(scope: str = "core") -> list[str]:
    """Return ordered 5°x5° GBA tile names (`core` 42 urban tiles, or `all` 65 with core first)."""
    core_set: set[str] = set()
    for _code, (lon, lat) in _PROVINCES.items():
        core_set.update(gba_tile_names_for_bbox(lon - 0.2, lat - 0.2, lon + 0.2, lat + 0.2))
    for _cid, (_code, _name, lon, lat) in _CITIES.items():
        core_set.update(gba_tile_names_for_bbox(lon - 0.2, lat - 0.2, lon + 0.2, lat + 0.2))
    for w in range(100, 130, 5):
        for s in range(20, 46, 5):
            core_set.update(gba_tile_names_for_bbox(w + 0.5, s + 0.5, w + 4.5, s + 4.5))
    core_sorted = sorted(core_set)
    if scope == "core":
        return core_sorted

    all_set: set[str] = set(core_set)
    adm_env = os.environ.get("UD_CHINA_ADMIN_SHP", "").strip()
    adm_shp = Path(adm_env) if adm_env else None
    if adm_shp and adm_shp.is_file():
        import geopandas as gpd
        from shapely.geometry import box

        adm = gpd.read_file(adm_shp)
        adm["geometry"] = adm.geometry.make_valid()
        for w in range(70, 136, 5):
            for s in range(15, 55, 5):
                if adm.geometry.intersects(box(w, s, w + 5, s + 5)).any():
                    all_set.update(gba_tile_names_for_bbox(w + 0.1, s + 0.1, w + 4.9, s + 4.9))
    else:
        all_set.update(gba_tile_names_for_bbox(73.0, 18.0, 135.0, 54.0))

    outer_sorted = sorted(all_set - core_set)
    return core_sorted + outer_sorted


def _oss_sign(
    method: str,
    canonical_resource: str,
    ak_id: str,
    ak_secret: str,
    content_type: str = "application/octet-stream",
) -> dict[str, str]:
    date_str = formatdate(usegmt=True)
    string_to_sign = f"{method}\n\n{content_type}\n{date_str}\n{canonical_resource}"
    sig = base64.b64encode(
        hmac.new(ak_secret.encode("utf-8"), string_to_sign.encode("utf-8"), hashlib.sha1).digest()
    ).decode("ascii")
    headers: dict[str, str] = {"Date": date_str, "Authorization": f"OSS {ak_id}:{sig}"}
    if content_type:
        headers["Content-Type"] = content_type
    return headers


def _oss_url(object_key: str, query: str = "") -> str:
    base = f"https://{OSS_BUCKET}.{OSS_ENDPOINT}/{object_key.lstrip('/')}"
    return f"{base}?{query}" if query else base


def _oss_head_size(object_key: str) -> int | None:
    s = _get_direct_session()
    try:
        r = s.head(_oss_url(object_key), timeout=(6, 12))
        if r.status_code == 200:
            cl = r.headers.get("Content-Length")
            return int(cl) if cl and cl.isdigit() else 0
    except Exception:
        pass
    return None


def _upstream_head_size(url: str) -> int | None:
    s = _get_direct_session()
    for att in range(4):
        try:
            r = s.head(url, allow_redirects=True, timeout=(10, 15))
            if r.status_code == 404:
                return None
            if r.status_code == 200:
                cl = r.headers.get("Content-Length")
                return int(cl) if cl and cl.isdigit() else None
        except Exception:
            time.sleep(0.6 * (att + 1))
    return None


def _oss_upload_multipart_or_put(
    local_path: Path,
    object_key: str,
    ak_id: str,
    ak_secret: str,
    *,
    part_mb: int = 16,
    upload_workers: int = 3,
) -> None:
    total_size = local_path.stat().st_size
    s = _get_direct_session()
    if total_size <= 48 * 1024 * 1024:
        for att in range(1, 4):
            try:
                headers = _oss_sign("PUT", f"/{OSS_BUCKET}/{object_key}", ak_id, ak_secret)
                headers["Content-Length"] = str(total_size)
                with local_path.open("rb") as fh:
                    r = s.put(_oss_url(object_key), data=fh, headers=headers, timeout=(15, 600))
                if r.status_code in (200, 201):
                    return
                raise RuntimeError(f"OSS PUT {r.status_code}: {r.text[:200]}")
            except Exception:
                if att == 3:
                    raise
                time.sleep(2.0 * att)
        return

    init_res = s.post(
        _oss_url(object_key, "uploads"),
        headers=_oss_sign("POST", f"/{OSS_BUCKET}/{object_key}?uploads", ak_id, ak_secret),
        timeout=(15, 30),
    )
    if init_res.status_code not in (200, 201):
        raise RuntimeError(f"InitiateMultipartUpload failed ({init_res.status_code}): {init_res.text[:200]}")
    upload_id = ET.fromstring(init_res.text).findtext("UploadId") or ""
    if not upload_id:
        raise RuntimeError("Missing UploadId from OSS InitiateMultipartUpload")

    part_size = max(5 * 1024 * 1024, part_mb * 1024 * 1024)
    part_ranges = [(idx + 1, st, min(total_size, st + part_size) - st) for idx, st in enumerate(range(0, total_size, part_size))]

    def _upload_part(part_spec: tuple[int, int, int]) -> tuple[int, str]:
        pnum, offset, length = part_spec
        ps = _get_direct_session()
        query = f"partNumber={pnum}&uploadId={upload_id}"
        canon = f"/{OSS_BUCKET}/{object_key}?{query}"
        with local_path.open("rb") as fh:
            fh.seek(offset)
            buf = fh.read(length)
        for att in range(1, 5):
            try:
                hdrs = _oss_sign("PUT", canon, ak_id, ak_secret)
                hdrs["Content-Length"] = str(len(buf))
                pr = ps.put(_oss_url(object_key, query), data=buf, headers=hdrs, timeout=(15, 300))
                if pr.status_code not in (200, 201):
                    raise RuntimeError(f"Part {pnum} HTTP {pr.status_code}: {pr.text[:200]}")
                return pnum, pr.headers.get("ETag", "").strip()
            except Exception:
                if att == 4:
                    raise
                time.sleep(2.0 * att)
        raise RuntimeError(f"Part {pnum} failed")

    try:
        parts_etags: list[tuple[int, str]] = []
        with ThreadPoolExecutor(max_workers=max(1, upload_workers)) as pool:
            futs = [pool.submit(_upload_part, spec) for spec in part_ranges]
            for fut in as_completed(futs):
                parts_etags.append(fut.result())
        parts_etags.sort(key=lambda x: x[0])

        xml_parts = "".join(f"<Part><PartNumber>{n}</PartNumber><ETag>{et}</ETag></Part>" for n, et in parts_etags)
        body = f"<CompleteMultipartUpload>{xml_parts}</CompleteMultipartUpload>".encode("utf-8")
        comp_query = f"uploadId={upload_id}"
        comp_hdrs = _oss_sign("POST", f"/{OSS_BUCKET}/{object_key}?{comp_query}", ak_id, ak_secret, content_type="application/xml")
        comp_res = s.post(_oss_url(object_key, comp_query), data=body, headers=comp_hdrs, timeout=(15, 60))
        if comp_res.status_code not in (200, 201):
            raise RuntimeError(f"CompleteMultipartUpload failed ({comp_res.status_code}): {comp_res.text[:200]}")
    except Exception:
        try:
            ab_query = f"uploadId={upload_id}"
            s.delete(_oss_url(object_key, ab_query), headers=_oss_sign("DELETE", f"/{OSS_BUCKET}/{object_key}?{ab_query}", ak_id, ak_secret, content_type=""), timeout=15)
        except Exception:
            pass
        raise


def _download_tile_segmented(url: str, dest: Path, total_size: int, *, conns: int = 8, chunk_bytes: int = 4 * 1024 * 1024) -> None:
    parts_dir = dest.parent / f".{dest.stem}.parts"
    parts_dir.mkdir(parents=True, exist_ok=True)
    ranges = [(st, min(total_size - 1, st + chunk_bytes - 1)) for st in range(0, total_size, chunk_bytes)]

    def _fetch(idx: int) -> tuple[Path, int, bool]:
        st, en = ranges[idx]
        exp_len = en - st + 1
        pf = parts_dir / f"part_{idx:05d}"
        if pf.is_file() and pf.stat().st_size == exp_len:
            return pf, exp_len, True
        sess = _get_direct_session()
        last_exc: Exception | None = None
        for att in range(1, 7):
            try:
                with sess.get(url, headers={"Range": f"bytes={st}-{en}", "Accept-Encoding": "identity"}, stream=True, timeout=(15, 60)) as r:
                    if r.status_code != 206:
                        raise IOError(f"HTTP {r.status_code} (expected 206)")
                    buf = bytearray()
                    for chunk in r.iter_content(chunk_size=256 * 1024):
                        if chunk:
                            buf.extend(chunk)
                    if len(buf) != exp_len:
                        raise IOError(f"Truncated chunk {idx}: {len(buf)}/{exp_len}")
                tmp_p = parts_dir / f"part_{idx:05d}.tmp"
                tmp_p.write_bytes(buf)
                tmp_p.replace(pf)
                return pf, exp_len, False
            except Exception as exc:
                last_exc = exc
                time.sleep(min(8.0, 0.8 * att))
        raise RuntimeError(f"Chunk {idx} failed: {last_exc}")

    done_bytes = 0
    fetched_bytes = 0
    t_dl_start = time.perf_counter()
    last_log_t = t_dl_start
    with ThreadPoolExecutor(max_workers=conns) as pool:
        futs = [pool.submit(_fetch, i) for i in range(len(ranges))]
        for f in as_completed(futs):
            _, nbytes, from_cache = f.result()
            done_bytes += nbytes
            if not from_cache:
                fetched_bytes += nbytes
            now = time.perf_counter()
            if now - last_log_t >= 30.0 and done_bytes < total_size:
                el = max(0.01, now - t_dl_start)
                _log(
                    f"    progress {dest.name}: {done_bytes / (1024**2):.1f}/{total_size / (1024**2):.1f} MB "
                    f"({done_bytes * 100.0 / max(1, total_size):.1f}%, net {(fetched_bytes / (1024**2)) / el:.2f} MB/s)"
                )
                last_log_t = now

    tmp_out = dest.with_suffix(".parquet.part")
    with tmp_out.open("wb") as out_fh:
        for idx in range(len(ranges)):
            with (parts_dir / f"part_{idx:05d}").open("rb") as in_fh:
                shutil.copyfileobj(in_fh, out_fh, length=1024 * 1024)
    if tmp_out.stat().st_size != total_size:
        raise ValueError(f"Assembled size mismatch {tmp_out.stat().st_size} != {total_size}")
    tmp_out.replace(dest)
    shutil.rmtree(parts_dir, ignore_errors=True)


def _upload_and_cleanup(
    local_f: Path,
    key: str,
    idx: int,
    total: int,
    tile: str,
    up_size: int,
    ak_id: str,
    ak_secret: str,
    *,
    keep_local: bool,
) -> None:
    """Upload one finished GeoParquet tile to OSS and unlink local copy unless kept."""
    _log(f"[{idx}/{total}] Uploading {tile} -> {_oss_url(key)} ...")
    t0 = time.perf_counter()
    _oss_upload_multipart_or_put(local_f, key, ak_id, ak_secret)
    dt = max(0.01, time.perf_counter() - t0)
    _log(f"[{idx}/{total}] Uploaded {tile} ({up_size / (1024**2):.1f} MB) in {dt:.1f}s ({(up_size / (1024**2)) / dt:.2f} MB/s)")
    if not keep_local:
        local_f.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync China GBA 2025 GeoParquet tiles to Aliyun OSS.")
    parser.add_argument("--scope", choices=("core", "all"), default="core", help="core (42 urban tiles, ~15.6 GB) or all (65 tiles, ~26.0 GB)")
    parser.add_argument("--tiles", nargs="*", help="Explicit tile filenames (e.g. e125_n45_e130_n40.parquet)")
    parser.add_argument("--check-only", action="store_true", help="Only check which tiles exist in OSS")
    parser.add_argument("--cache-dir", default=str(ROOT / "tmp_gba_sync"), help="Local staging directory")
    parser.add_argument("--range-conns", type=int, default=12, help="Concurrent HTTP Range download connections per tile")
    parser.add_argument("--keep-local", action="store_true", help="Keep local tile files after uploading to OSS")
    args = parser.parse_args()

    tiles = sorted(set(args.tiles)) if args.tiles else compute_china_gba_tiles(args.scope)

    if args.check_only:
        present = 0
        for t in tiles:
            sz = _oss_head_size(f"{GBA_OSS_PREFIX}/{t}")
            if sz is not None:
                present += 1
            _log(f"{t:30s} -> {'OK (' + f'{sz/(1024**2):.1f} MB)' if sz is not None else 'MISSING'}")
        _log(f"\nTotal in OSS ({GBA_OSS_PREFIX}/): {present}/{len(tiles)}")
        return 0

    ak_id = os.environ.get("OSS_ACCESS_KEY_ID", "").strip()
    ak_secret = os.environ.get("OSS_ACCESS_KEY_SECRET", "").strip()
    if not ak_id or not ak_secret:
        print("ERROR: Set OSS_ACCESS_KEY_ID and OSS_ACCESS_KEY_SECRET.", file=sys.stderr)
        return 1

    cache_dir = Path(args.cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    conns = max(1, min(24, int(args.range_conns or 12)))

    pending_uploads: list[Future[None]] = []
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="oss-upload") as upload_pool:
        for idx, t in enumerate(tiles, 1):
            pending_uploads = [f for f in pending_uploads if not (f.done() and f.result() is None)]
            while len(pending_uploads) >= 2:
                pending_uploads.pop(0).result()

            key = f"{GBA_OSS_PREFIX}/{t}"
            up_url = f"{GBA_BASE_URL.rstrip('/')}/{t}"
            up_size = _upstream_head_size(up_url)
            if up_size is None:
                _log(f"[{idx}/{len(tiles)}] SKIP {t} (404 on upstream)")
                continue
            oss_sz = _oss_head_size(key)
            if oss_sz is not None and oss_sz == up_size:
                _log(f"[{idx}/{len(tiles)}] SKIP {t} (already in OSS: {oss_sz / (1024**2):.1f} MB)")
                if not args.keep_local:
                    (cache_dir / t).unlink(missing_ok=True)
                continue

            local_f = cache_dir / t
            if not (local_f.is_file() and local_f.stat().st_size == up_size):
                _log(f"[{idx}/{len(tiles)}] Downloading {t} ({up_size / (1024**2):.1f} MB, {conns} conns) ...")
                t0 = time.perf_counter()
                _download_tile_segmented(up_url, local_f, up_size, conns=conns)
                _log(f"[{idx}/{len(tiles)}] Downloaded {t} in {time.perf_counter() - t0:.1f}s")

            fut = upload_pool.submit(
                _upload_and_cleanup,
                local_f,
                key,
                idx,
                len(tiles),
                t,
                up_size,
                ak_id,
                ak_secret,
                keep_local=args.keep_local,
            )
            pending_uploads.append(fut)

        for fut in pending_uploads:
            fut.result()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
