"""Field evidence closed loop: project-materials.duckdb paragraph jump, numbered survey map PNG, and backfill staleness.

All field survey records persist exclusively inside <project_dir>/harness-proposals.duckdb.
Updating field evidence never mutates workspace.duckdb and automatically marks prior
proposal_tree_nodes as stale_needs_recompute so outdated plans cannot be silently adopted.
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
from io import BytesIO
import json
from pathlib import Path
import re
from typing import Any
from uuid import uuid4

import duckdb
from PIL import Image, ImageDraw
from pyproj import Transformer
from shapely import force_2d
from shapely.geometry import Point, shape
from shapely.ops import transform as shapely_transform

from desktop.backend import project_materials as pm
from desktop.backend.harness_r0 import spatial
from desktop.backend.harness_sp1.store import (
    StoreError,
    WorkingAnchorStore,
    _DB_CONFIG,
    _DB_LOCK,
    _check_ref,
    _db_path,
    _encode,
    _init_tables,
)
from desktop.backend.harness_sp2.rules_engine import LEGAL_DISCLAIMER

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_VALID_VERIF = frozenset({"field_verified", "document_supported", "unverified", "conflict"})


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _init_evidence_tables(db: duckdb.DuckDBPyConnection) -> None:
    _init_tables(db)
    db.execute("""
        CREATE TABLE IF NOT EXISTS field_evidence_state (
            project_id VARCHAR PRIMARY KEY,
            evidence_revision BIGINT NOT NULL,
            updated_at VARCHAR NOT NULL
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS field_survey_records (
            project_id VARCHAR NOT NULL,
            record_id VARCHAR NOT NULL,
            target_ref VARCHAR NOT NULL,
            anchor_id VARCHAR,
            verification_status VARCHAR NOT NULL,
            access VARCHAR,
            open_conditions VARCHAR,
            protection_status VARCHAR,
            photo_name VARCHAR,
            photo_sha256 VARCHAR,
            photo_size_bytes BIGINT,
            material_id VARCHAR,
            material_block BIGINT,
            material_start BIGINT,
            material_end BIGINT,
            notes VARCHAR NOT NULL,
            boundary_revision VARCHAR,
            project_version BIGINT,
            created_at VARCHAR NOT NULL,
            PRIMARY KEY (project_id, record_id)
        )
    """)


def list_project_materials(engine, project_id: str) -> dict[str, Any]:
    """Read-only catalog listing from local project-materials.duckdb."""
    catalog = pm.access(engine, project_id)
    return catalog.model_dump()


def search_project_materials(engine, project_id: str, query: str) -> dict[str, Any]:
    """Read-only substring search returning exact block numbers and character offsets."""
    q = str(query or "").strip()[: pm.MAX_QUERY]
    if not q:
        raise StoreError("EMPTY_SEARCH_QUERY", 422)
    result = pm.access(engine, project_id, query=q)
    return result.model_dump()


def jump_to_material_paragraph(
    engine,
    project_id: str,
    material_id: str,
    *,
    block_number: int | None = None,
    start: int | None = None,
    end: int | None = None,
) -> dict[str, Any]:
    """Jump directly to an immutable paragraph block and character offset inside project-materials.duckdb."""
    preview = pm.access(engine, project_id, material_id=material_id)
    blocks = preview.blocks
    if not blocks:
        return {
            "project_id": project_id,
            "material": preview.item.model_dump(),
            "block": None,
            "context_blocks": [],
            "highlight": None,
        }
    target_idx = 0
    if block_number is not None:
        for i, blk in enumerate(blocks):
            if blk.number == block_number:
                target_idx = i
                break
        else:
            raise StoreError("MATERIAL_BLOCK_NOT_FOUND", 404)
    blk = blocks[target_idx]
    text = blk.text
    hl = None
    if start is not None and end is not None and 0 <= start < end <= len(text):
        hl = {
            "start": start,
            "end": end,
            "before": text[:start],
            "match": text[start:end],
            "after": text[end:],
        }
    lo = max(0, target_idx - 1)
    hi = min(len(blocks), target_idx + 2)
    return {
        "project_id": project_id,
        "material": preview.item.model_dump(),
        "block": blk.model_dump(),
        "context_blocks": [b.model_dump() for b in blocks[lo:hi]],
        "highlight": hl,
    }


def render_numbered_survey_map(
    boundary_geojson: dict[str, Any],
    survey_items: list[dict[str, Any]],
    *,
    context_roads: list[dict[str, Any]] | None = None,
    context_buildings: list[dict[str, Any]] | None = None,
    title: str = "Field Survey Map (SP2)",
) -> bytes:
    """Render a crisp 1200x760 projected-metric (1:1 aspect ratio) numbered field-survey PNG with scale bar & legend."""
    import math

    width, height = 1200, 760
    map_w = 780
    pad = 42
    img = Image.new("RGB", (width, height), (247, 248, 250))
    draw = ImageDraw.Draw(img)

    # Map canvas background + right legend panel
    draw.rectangle([16, 16, map_w, height - 48], fill=(255, 255, 255), outline=(210, 216, 224), width=2)
    draw.rectangle([map_w + 16, 16, width - 16, height - 48], fill=(255, 255, 255), outline=(210, 216, 224), width=2)

    b_wgs = force_2d(shape(boundary_geojson))
    plane = spatial._plane("EPSG:4326", b_wgs)
    analysis_crs = plane.dst.to_string()
    fallback_tf = Transformer.from_crs(plane.src, plane.dst, always_xy=True).transform

    def _proj(g):
        g2 = force_2d(g)
        try:
            return plane.project(g2)
        except Exception:
            return shapely_transform(fallback_tf, g2)

    b_geom = _proj(b_wgs)
    minx, miny, maxx, maxy = b_geom.bounds

    proj_items: list[tuple[int, dict[str, Any], tuple[float, float] | None]] = []
    for idx, item in enumerate(survey_items, 1):
        coord = item.get("coord")
        pt_xy: tuple[float, float] | None = None
        if isinstance(coord, (list, tuple)) and len(coord) == 2:
            try:
                p_m = _proj(Point(float(coord[0]), float(coord[1])))
                pt_xy = (float(p_m.x), float(p_m.y))
                minx = min(minx, pt_xy[0])
                maxx = max(maxx, pt_xy[0])
                miny = min(miny, pt_xy[1])
                maxy = max(maxy, pt_xy[1])
            except Exception:
                pt_xy = None
        proj_items.append((idx, item, pt_xy))

    span_x = max(maxx - minx, 10.0)
    span_y = max(maxy - miny, 10.0)
    inner_w = (map_w - 16) - 2 * pad
    inner_h = (height - 64) - 2 * pad
    scale = min(inner_w / span_x, inner_h / span_y)
    ox = 16 + pad + (inner_w - span_x * scale) / 2.0
    oy = 16 + pad + (inner_h - span_y * scale) / 2.0

    def to_px(x: float, y: float) -> tuple[float, float]:
        return (ox + (x - minx) * scale, oy + (maxy - y) * scale)

    def draw_geom(g, *, fill=None, outline=(148, 163, 184), width_px=2):
        if g.is_empty:
            return
        gt = g.geom_type
        if gt == "Polygon":
            pts = [to_px(x, y) for x, y in g.exterior.coords]
            if len(pts) >= 3:
                if fill is not None:
                    draw.polygon(pts, fill=fill, outline=outline)
                else:
                    draw.line(pts, fill=outline, width=width_px)
        elif gt == "LineString":
            pts = [to_px(x, y) for x, y in g.coords]
            if len(pts) >= 2:
                draw.line(pts, fill=outline, width=width_px)
        elif hasattr(g, "geoms"):
            for sub in g.geoms:
                draw_geom(sub, fill=fill, outline=outline, width_px=width_px)

    # Context buildings and roads (projected into exact metric CRS)
    for raw_b in (context_buildings or [])[:300]:
        try:
            draw_geom(_proj(shape(raw_b)), fill=(226, 232, 240), outline=(186, 198, 212), width_px=1)
        except Exception:
            continue
    for raw_r in (context_roads or [])[:400]:
        try:
            draw_geom(_proj(shape(raw_r)), outline=(148, 163, 184), width_px=2)
        except Exception:
            continue

    # Red study boundary
    draw_geom(b_geom, outline=(225, 29, 72), width_px=3)

    # Numbered callout circles (projected coordinates)
    for idx, item, pt_xy in proj_items[:40]:
        if pt_xy is None:
            continue
        num = int(item.get("survey_no") or idx)
        px, py = to_px(pt_xy[0], pt_xy[1])
        is_priority = item.get("reason_code") in ("PRIORITY_CHECK", "HIGH_MPI_REVIEW")
        badge_fill = (209, 66, 52) if is_priority else (202, 112, 0)
        r = 12
        draw.ellipse([px - r, py - r, px + r, py + r], fill=badge_fill, outline=(255, 255, 255), width=2)
        txt = str(num)
        draw.text((px - (3.5 * len(txt)), py - 5), txt, fill=(255, 255, 255))

    # Metric scale bar inside bottom-left of map canvas
    target_bar_m = max(10.0, span_x * 0.22)
    exp = 10.0 ** math.floor(math.log10(target_bar_m))
    bar_m = exp
    for mult in (1.0, 2.0, 5.0, 10.0):
        if mult * exp >= target_bar_m * 0.7:
            bar_m = mult * exp
            break
    bar_px = max(24.0, min(180.0, bar_m * scale))
    bx0, by0 = 32, height - 66
    draw.line([(bx0, by0), (bx0 + bar_px, by0)], fill=(15, 23, 42), width=3)
    draw.line([(bx0, by0 - 5), (bx0, by0 + 5)], fill=(15, 23, 42), width=2)
    draw.line([(bx0 + bar_px, by0 - 5), (bx0 + bar_px, by0 + 5)], fill=(15, 23, 42), width=2)
    draw.text((bx0, by0 - 18), f"{int(bar_m)} m  ({analysis_crs})", fill=(15, 23, 42))

    # Right legend panel (ASCII-safe default bitmap font labels + item indices/refs/codes)
    lx = map_w + 30
    draw.text((lx, 28), f"{title[:42]}", fill=(15, 23, 42))
    draw.text((lx, 48), f"Items: {len(survey_items)} | Red=Priority  Amber=Insufficient", fill=(71, 85, 105))
    draw.line([(lx, 68), (width - 30, 68)], fill=(226, 232, 240), width=1)
    y_cursor = 80
    for idx, item in enumerate(survey_items[:28], 1):
        num = int(item.get("survey_no") or idx)
        ref = str(item.get("feature_ref") or "")[:24]
        rc = str(item.get("reason_code") or "CHECK")[:20]
        draw.text((lx, y_cursor), f"#{num:02d} [{rc}] {ref}", fill=(30, 41, 59))
        y_cursor += 21
        if y_cursor > height - 70:
            draw.text((lx, y_cursor), f"... +{len(survey_items) - idx} more items in JSON manifest", fill=(100, 116, 139))
            break

    # Footer bar
    draw.text(
        (20, height - 34),
        f"UltimateDESIGN Harness SP2 Field Survey Sheet | Projected 1:1 CRS: {analysis_crs} | Program check hint only, not statutory approval.",
        fill=(71, 85, 105),
    )

    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class FieldEvidenceStore:
    """Persists field survey photo/status backfills and automatically invalidates prior proposal tree nodes."""

    def __init__(self, folder: Path | str, project_id: str):
        self.folder = Path(folder)
        self.project_id = _check_ref(project_id, "INVALID_PROJECT_ID")

    def list_records(self, limit: int = 100) -> dict[str, Any]:
        cap = max(1, min(300, int(limit)))
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return {"project_id": self.project_id, "evidence_revision": 0, "items": []}
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_evidence_tables(db)
                st = db.execute(
                    "SELECT evidence_revision FROM field_evidence_state WHERE project_id = ?",
                    [self.project_id],
                ).fetchone()
                ev_rev = int(st[0]) if st else 0
                rows = db.execute(
                    """
                    SELECT record_id, target_ref, anchor_id, verification_status, access,
                           open_conditions, protection_status, photo_name, photo_sha256,
                           photo_size_bytes, material_id, material_block, material_start,
                           material_end, notes, boundary_revision, project_version, created_at
                    FROM field_survey_records
                    WHERE project_id = ?
                    ORDER BY created_at DESC, record_id DESC
                    LIMIT ?
                    """,
                    [self.project_id, cap],
                ).fetchall()
                items = [
                    {
                        "record_id": r[0],
                        "target_ref": r[1],
                        "anchor_id": r[2],
                        "verification_status": r[3],
                        "access": r[4],
                        "open_conditions": r[5],
                        "protection_status": r[6],
                        "photo_name": r[7],
                        "photo_sha256": r[8],
                        "photo_size_bytes": r[9],
                        "material_id": r[10],
                        "material_block": r[11],
                        "material_start": r[12],
                        "material_end": r[13],
                        "notes": r[14],
                        "boundary_revision": r[15],
                        "project_version": r[16],
                        "created_at": r[17],
                    }
                    for r in rows
                ]
                return {"project_id": self.project_id, "evidence_revision": ev_rev, "items": items}

    def record_backfill(
        self,
        *,
        target_ref: str,
        verification_status: str,
        notes: str,
        anchor_id: str | None = None,
        access: str | None = None,
        open_conditions: str | None = None,
        protection_status: str | None = None,
        photo_name: str | None = None,
        photo_sha256: str | None = None,
        photo_size_bytes: int | None = None,
        material_id: str | None = None,
        material_block: int | None = None,
        material_start: int | None = None,
        material_end: int | None = None,
        boundary_revision: str | None = None,
        project_version: int | None = None,
    ) -> dict[str, Any]:
        tref = _check_ref(target_ref, "INVALID_TARGET_REF")
        if verification_status not in _VALID_VERIF:
            raise StoreError("INVALID_VERIFICATION_STATUS")
        clean_notes = str(notes or "").strip()[:500]
        if not clean_notes:
            raise StoreError("NOTES_REQUIRED")
        if photo_sha256 is not None and not _SHA256_RE.fullmatch(photo_sha256):
            raise StoreError("INVALID_PHOTO_SHA256")
        if photo_name is not None:
            # Never store raw OS path separators; keep basename only
            clean_photo_name = Path(str(photo_name)).name[:120]
            if not clean_photo_name:
                clean_photo_name = None
        else:
            clean_photo_name = None
        if anchor_id is not None:
            anchor_id = _check_ref(anchor_id, "INVALID_ANCHOR_ID")
        if access is not None and access not in ("open", "closed", "unknown"):
            raise StoreError("INVALID_ACCESS_STATUS")
        if protection_status is not None and protection_status not in ("clear", "protected", "unknown"):
            raise StoreError("INVALID_PROTECTION_STATUS")

        rec_id = f"fev_{uuid4().hex[:12]}"
        now = _now_iso()
        invalidated_ids: list[str] = []

        with _DB_LOCK:
            path = _db_path(self.folder)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_evidence_tables(db)
                db.execute("BEGIN TRANSACTION")
                try:
                    st = db.execute(
                        "SELECT evidence_revision FROM field_evidence_state WHERE project_id = ?",
                        [self.project_id],
                    ).fetchone()
                    new_rev = (int(st[0]) if st else 0) + 1
                    if st is None:
                        db.execute(
                            "INSERT INTO field_evidence_state(project_id, evidence_revision, updated_at) VALUES (?, ?, ?)",
                            [self.project_id, new_rev, now],
                        )
                    else:
                        db.execute(
                            "UPDATE field_evidence_state SET evidence_revision = ?, updated_at = ? WHERE project_id = ?",
                            [new_rev, now, self.project_id],
                        )

                    db.execute(
                        """
                        INSERT INTO field_survey_records(
                            project_id, record_id, target_ref, anchor_id, verification_status,
                            access, open_conditions, protection_status, photo_name, photo_sha256,
                            photo_size_bytes, material_id, material_block, material_start, material_end,
                            notes, boundary_revision, project_version, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            self.project_id,
                            rec_id,
                            tref,
                            anchor_id,
                            verification_status,
                            access,
                            open_conditions,
                            protection_status,
                            clean_photo_name,
                            photo_sha256,
                            photo_size_bytes,
                            material_id,
                            material_block,
                            material_start,
                            material_end,
                            clean_notes,
                            boundary_revision,
                            project_version,
                            now,
                        ],
                    )

                    # Automatically mark prior non-stale proposal_tree_nodes as stale_needs_recompute!
                    tree_rows = db.execute(
                        """
                        SELECT node_id, status, payload_json
                        FROM proposal_tree_nodes
                        WHERE project_id = ? AND status != 'stale_needs_recompute'
                        """,
                        [self.project_id],
                    ).fetchall()
                    for nid, old_status, payload_raw in tree_rows:
                        payload = json.loads(payload_raw)
                        payload["stale_reason"] = "FIELD_EVIDENCE_UPDATED"
                        payload["stale_trigger_record_id"] = rec_id
                        payload["prior_status"] = old_status
                        db.execute(
                            """
                            UPDATE proposal_tree_nodes
                            SET status = 'stale_needs_recompute', payload_json = ?
                            WHERE project_id = ? AND node_id = ?
                            """,
                            [_encode(payload), self.project_id, nid],
                        )
                        invalidated_ids.append(str(nid))

                    db.execute("COMMIT")
                except Exception:
                    db.execute("ROLLBACK")
                    raise

        # If linked to a working anchor, sync its verified/access/protection status via WorkingAnchorStore
        anchor_updated = False
        if anchor_id is not None:
            try:
                props_patch: dict[str, Any] = {
                    "verified": verification_status in ("field_verified", "document_supported"),
                    "evidence_source": f"现场回填 {rec_id}" + (f" ({clean_photo_name})" if clean_photo_name else ""),
                    "notes": clean_notes[:200],
                    "origin": "human",
                }
                if access is not None:
                    props_patch["access"] = access
                if open_conditions is not None:
                    props_patch["open_conditions"] = open_conditions
                if protection_status is not None:
                    props_patch["protection_status"] = protection_status
                WorkingAnchorStore(self.folder, self.project_id).update(anchor_id, properties=props_patch)
                anchor_updated = True
            except StoreError:
                anchor_updated = False

        return {
            "status": "ok",
            "record_id": rec_id,
            "evidence_revision": new_rev,
            "anchor_updated": anchor_updated,
            "invalidated_tree_node_ids": invalidated_ids,
            "invalidated_count": len(invalidated_ids),
            "notice": (
                f"已登记现场证据回填（修订 e{new_rev}），并自动将 {len(invalidated_ids)} 份旧方案标为已失效（需重算）。"
                if invalidated_ids
                else f"已登记现场证据回填（修订 e{new_rev}）。"
            ),
        }
