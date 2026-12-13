"""Batch-download & verify all 34 Chinese provincial OSM Shapefiles (2026) and local 2021 DataV admin boundaries.

Usage:
  python tools/sync_china_gis_archive.py --out "E:\\资料\\china-gis-data-2026"
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import zipfile

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.engines.china_gis_catalog import (  # noqa: E402
    CHINA_OSM_PROVINCES,
    DATA_REPO,
    DATAV_ADMIN_BASELINE,
    DATAV_ADMIN_YEAR,
    DATAV_APPROVAL_NO,
    DATAV_USAGE_NOTICE,
    DEFAULT_RELEASE_TAG,
    OSM_ATTRIBUTION,
    ProvinceOsmEntry,
    compute_sha256,
    download_admin_boundary,
    download_file_resumable,
    inspect_shapefile_dir,
    parse_geofabrik_readme_snapshot,
    safe_extract_zip,
)


def _sync_one_province(entry: ProvinceOsmEntry, osm_zip_dir: Path, osm_extract_root: Path, staging_dir: Path, extract: bool) -> dict:
    # Check if already downloaded and valid for current month
    existing = sorted(osm_zip_dir.glob(f"{entry.id}-*-free.shp.zip"))
    if existing:
        zip_path = existing[-1]
        try:
            with zipfile.ZipFile(zip_path, "r") as zf:
                if zf.testzip() is None:
                    readme_text = ""
                    for n in zf.namelist():
                        if n.upper().endswith("README"):
                            readme_text = zf.read(n).decode("utf-8", errors="replace")
                            break
                    snap_iso, snap_date = parse_geofabrik_readme_snapshot(readme_text)
                    snap_month = snap_date[:7]
                    sha = compute_sha256(zip_path)
                    audit = None
                    if extract:
                        edir = osm_extract_root / f"{entry.id}-{snap_month}"
                        if not (edir / "gis_osm_roads_free_1.shp").exists():
                            safe_extract_zip(zip_path, edir)
                        audit = inspect_shapefile_dir(edir)
                    print(f"[SKIP-OK] {entry.id:15s} ({entry.name_zh}) | {zip_path.stat().st_size/1024/1024:6.1f} MB | {snap_date}", flush=True)
                    return {
                        "id": entry.id,
                        "name_zh": entry.name_zh,
                        "adcode": entry.adcode,
                        "data_year": snap_date[:4],
                        "snapshot_month": snap_month,
                        "snapshot_date": snap_date,
                        "snapshot_iso": snap_iso,
                        "zip_name": zip_path.name,
                        "size_bytes": zip_path.stat().st_size,
                        "sha256": sha,
                        "geofabrik_url": entry.geofabrik_url,
                        "github_url": f"https://github.com/{DATA_REPO}/releases/download/{DEFAULT_RELEASE_TAG}/{zip_path.name}",
                        "audit_status": audit["status"] if audit else "zip_verified",
                        "audit_layers": audit["layer_count"] if audit else None,
                    }
        except Exception:
            pass

    tmp_zip = staging_dir / f"{entry.id}-latest-free.shp.zip"
    dl = download_file_resumable(
        entry.geofabrik_url,
        tmp_zip,
        staging_dir,
        max_retries=4,
        timeout_sec=60,
    )
    readme_text = ""
    with zipfile.ZipFile(tmp_zip, "r") as zf:
        bad = zf.testzip()
        if bad is not None:
            raise ValueError(f"{entry.id} ZIP 校验失败: {bad}")
        for n in zf.namelist():
            if n.upper().endswith("README"):
                readme_text = zf.read(n).decode("utf-8", errors="replace")
                break
    snap_iso, snap_date = parse_geofabrik_readme_snapshot(readme_text)
    snap_month = snap_date[:7]
    final_zip = osm_zip_dir / f"{entry.id}-{snap_month}-free.shp.zip"
    tmp_zip.replace(final_zip)

    audit = None
    if extract:
        edir = osm_extract_root / f"{entry.id}-{snap_month}"
        safe_extract_zip(final_zip, edir)
        audit = inspect_shapefile_dir(edir)

    print(
        f"[DONE]    {entry.id:15s} ({entry.name_zh}) | {dl['size_bytes']/1024/1024:6.1f} MB | {snap_date} | audit={audit['status'] if audit else 'zip_ok'}",
        flush=True,
    )
    return {
        "id": entry.id,
        "name_zh": entry.name_zh,
        "adcode": entry.adcode,
        "data_year": snap_date[:4],
        "snapshot_month": snap_month,
        "snapshot_date": snap_date,
        "snapshot_iso": snap_iso,
        "zip_name": final_zip.name,
        "size_bytes": dl["size_bytes"],
        "sha256": dl["sha256"],
        "geofabrik_url": entry.geofabrik_url,
        "github_url": f"https://github.com/{DATA_REPO}/releases/download/{DEFAULT_RELEASE_TAG}/{final_zip.name}",
        "audit_status": audit["status"] if audit else "zip_verified",
        "audit_layers": audit["layer_count"] if audit else None,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Download and verify 34 Chinese provincial OSM packs + 2021 DataV admin boundaries.")
    parser.add_argument("--out", default=r"E:\资料\china-gis-data-2026", help="Target archive directory")
    parser.add_argument("--workers", type=int, default=3, help="Concurrent downloads (keep <= 3 for Geofabrik SSL stability)")
    parser.add_argument("--extract", action="store_true", help="Also extract all 34 provincial ZIPs")
    parser.add_argument("--skip-admin", action="store_true", help="Skip local 2021 DataV admin boundary archive")
    args = parser.parse_args()

    out_root = Path(args.out)
    osm_zip_dir = out_root / "osm-china-2026-12" / "zips"
    osm_extract_root = out_root / "osm-china-2026-12" / "extracted"
    staging_dir = out_root / "_staging"
    osm_zip_dir.mkdir(parents=True, exist_ok=True)
    staging_dir.mkdir(parents=True, exist_ok=True)

    # 1. Local 2021 DataV admin boundaries (GeoJSON + SHP, WGS-84, NOT uploaded to public GitHub Release)
    if not args.skip_admin:
        print("=== 1. Downloading local 2021 DataV Admin Boundaries (WGS-84 GeoJSON + SHP) ===", flush=True)
        admin_root = out_root / "admin-china-2021-wgs84-local-only"
        res_cn = download_admin_boundary("100000", include_children=True, crs_mode="wgs84", export_format="both", download_root=admin_root)
        print(f"  National 34 provinces: {res_cn['geojson_path']} & {res_cn['shp_path']}", flush=True)
        # Also download Jilin & major provinces city-level boundaries for convenient local use
        for p in CHINA_OSM_PROVINCES:
            try:
                download_admin_boundary(p.adcode, include_children=True, crs_mode="wgs84", export_format="both", download_root=admin_root)
            except Exception as exc:
                print(f"  [WARN] admin {p.adcode} ({p.name_zh}): {exc}", flush=True)
        (admin_root / "README_USAGE.txt").write_text(
            f"数据年份：{DATAV_ADMIN_YEAR} 年版（基线 {DATAV_ADMIN_BASELINE}，原审图号 {DATAV_APPROVAL_NO}）\n"
            f"坐标系：已按大陆加密区边界安全纠偏为 WGS-84 (EPSG:4326)\n"
            f"使用声明：{DATAV_USAGE_NOTICE}\n"
            f"注意：本目录仅用于本机学习研究留档，不随公开 GitHub Release 再分发。\n",
            encoding="utf-8",
        )

    # 2. Download all 34 provincial OSM Shapefile ZIPs from Geofabrik
    print(f"\n=== 2. Downloading all 34 provincial OSM Shapefiles (workers={args.workers}) ===", flush=True)
    results: list[dict] = []
    failures: list[tuple[str, str]] = []
    with ThreadPoolExecutor(max_workers=max(1, min(4, args.workers))) as ex:
        fut_map = {
            ex.submit(_sync_one_province, entry, osm_zip_dir, osm_extract_root, staging_dir, args.extract): entry
            for entry in CHINA_OSM_PROVINCES
        }
        for fut in as_completed(fut_map):
            entry = fut_map[fut]
            try:
                results.append(fut.result())
            except Exception as exc:
                failures.append((entry.id, str(exc)))
                print(f"[FAIL]    {entry.id:15s}: {exc}", flush=True)

    results.sort(key=lambda x: x["adcode"])
    total_bytes = sum(r["size_bytes"] for r in results)
    snap_months = sorted({r["snapshot_month"] for r in results})
    snap_month = snap_months[-1] if snap_months else "2026-12"

    manifest = {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "data_year": snap_month[:4],
        "snapshot_month": snap_month,
        "release_tag": DEFAULT_RELEASE_TAG,
        "data_repo": DATA_REPO,
        "crs": "EPSG:4326",
        "license": "ODbL-1.0",
        "attribution": OSM_ATTRIBUTION,
        "province_count": len(results),
        "total_size_bytes": total_bytes,
        "provinces": results,
    }

    manifest_path = out_root / "osm-china-2026-12" / "catalog.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    sha_lines = [f"{r['sha256']}  {r['zip_name']}" for r in results]
    (out_root / "osm-china-2026-12" / "SHA256SUMS.txt").write_text("\n".join(sha_lines) + "\n", encoding="utf-8")

    print(
        f"\n=== SUMMARY: {len(results)}/34 OK, {len(failures)} failed, total={total_bytes/1024/1024:.1f} MB ({total_bytes/1024**3:.2f} GB) ===",
        flush=True,
    )
    if failures:
        print("Failures:", failures, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
