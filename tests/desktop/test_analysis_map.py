"""Synthetic and bundled inputs only. Never use the live workspace or external services."""
import json
import math
import struct

import numpy as np
import pandas as pd
import pytest

from desktop.backend.routers import diagnosis as api
from test_diagnosis_ownership import PID, scene  # noqa: F401
from test_plot_observations import client_for


@pytest.mark.parametrize(("field", "expected"), [
    ("GVI", [0, .5, 1, 100, None, None, None, None]),
    ("gvi_pct", [0, .5, 1, 100, None, None, None, None]),
    ("GVI_ratio", [0, 50, 100, None, None, None, None, None]),
])
def test_explicit_gvi_schema_and_null_binary(scene, tmp_path, field, expected):
    engine, db, _ = scene
    records = pd.DataFrame({"ID": range(8), "Lng": 104., "Lat": 30.,
                            field: [0, .5, 1, 100, -1, 101, None, np.inf]})
    src = tmp_path / "measurements.csv"
    records.to_csv(src, index=False)
    db.execute("DROP TABLE gvi")
    engine._ingest_gvi(db, tmp_path / "points.parquet", src)
    assert [r[0] for r in db.execute("SELECT gvi FROM gvi ORDER BY point_id").fetchall()] == expected
    raw = engine.get_binary_layer("gvi", PID)
    offset = 4 + struct.unpack_from("<I", raw)[0]
    header = json.loads(raw[4:offset])
    values = np.frombuffer(raw, dtype=np.float32, offset=offset).reshape((-1, header["stride"]))
    assert [float(v) if math.isfinite(v) else None for v in values[:, 2]] == expected
    assert header["units"]["gvi"] == "percent_points"
    assert np.isnan(values[:, 3:]).all()


def test_conflicting_gvi_unit_columns_are_not_guessed(scene, tmp_path):
    engine, db, _ = scene
    src = tmp_path / "conflict.csv"
    src.write_text("Lng,Lat,GVI,GVI_ratio\n104,30,0.5,0.5\n")
    db.execute("DROP TABLE gvi")
    with pytest.raises(ValueError, match="GVI"):
        engine._ingest_gvi(db, tmp_path / "points.parquet", src)


def prepare(db):
    db.execute("""
        ALTER TABLE gvi ADD point_id INTEGER DEFAULT 0;
        UPDATE gvi SET point_id=1,gvi=NULL WHERE lon>104.05;
        CREATE TABLE boundary AS SELECT geom FROM plots;
        CREATE TABLE roads AS SELECT plot_id road_id,
          ST_MakeLine(ST_Point(min_lon,min_lat),ST_Point(max_lon,max_lat)) geom FROM plots;
        CREATE TABLE road_syntax_v2 AS SELECT *, .7 int_r400, 1.5 int_r800, 0 int_rn,
          0 choice_norm, 2 connectivity FROM roads;
    """)


def test_map_reads_only_current_owned_data(scene, monkeypatch):
    engine, db, registry = scene
    prepare(db)
    def forbidden(*args, **kwargs):
        pytest.fail("A map read may not run syntax.")
    monkeypatch.setattr(engine, "analyze_full_network_syntax", forbidden)
    monkeypatch.setattr(engine, "get_spatial_syntax_summary", forbidden)
    with client_for(scene, monkeypatch) as c:
        assert c.get("analysis-map", params={"project_id": "other"}).status_code == 409
        assert c.post("spatial-syntax/run", json={"project_id": "other"}).status_code == 409
        assert c.get("spatial-syntax/summary").json()["summary"] == {}
        q = {"project_id": PID}
        res = c.get("analysis-map", params=q)
        assert res.status_code == 200, res.text
        payload = res.json()
        assert payload["diagnosis_stamp"] == "1:1"
        assert payload["project_id"] == PID and payload["project_version"] == 1
        assert [p["gvi"] for p in payload["points"]] == [0, None]
        assert len(payload["roads"]) == len(payload["boundary"]) == 2
        assert not payload["segments"] and not payload["syntax"]
        assert not engine.load_stage_bus_flat(PID)
        q["diagnosis_stamp"] = payload["diagnosis_stamp"]
        assert c.get("analysis-map/check", params=q).status_code == 200
        registry.stamp += 1
        assert c.get("analysis-map/check", params=q).status_code == 409


def test_receipt_shared_by_map_and_summary(scene, monkeypatch):
    engine, db, registry = scene
    prepare(db)
    summary = {"project_id": PID, "project_version": 1, "diagnosis_stamp": "1:1",
               "total_segments": 2, "scope_mode": "boundary", "buffer_m": 500,
               "include_footpaths": True, "weight_model": "legacy_metric_proxy"}
    monkeypatch.setattr(engine, "load_stage_bus_flat", lambda *_: {f"04_{api.SK.SPATIAL_SYNTAX}": summary})
    with client_for(scene, monkeypatch) as c:
        data = lambda: c.get("analysis-map", params={"project_id": PID}).json()
        valid = data()
        assert len(valid["segments"]) == 2
        assert valid["segments"][0]["choice_norm"] == 0
        assert valid["syntax"]["buffer_m"] == 500
        assert c.get("spatial-syntax/summary").json()["summary"]["total_segments"] == 2
        summary["total_segments"] = 7
        assert not data()["segments"]
        summary["total_segments"] = 2
        registry.stamp += 1
        assert not data()["segments"]
        assert c.get("spatial-syntax/summary").json()["summary"] == {}


def test_reject_project_switch_during_snapshot(scene, monkeypatch):
    engine, db, registry = scene
    prepare(db)
    def delayed(*_):
        registry.stamp += 1
        return {}
    monkeypatch.setattr(engine, "load_stage_bus_flat", delayed)
    with client_for(scene, monkeypatch) as c:
        assert c.get("analysis-map", params={"project_id": PID}).status_code == 409


def test_bundled_demo_recompute_and_export_snapshot(scene, monkeypatch, tmp_path):
    """Recompute the bundled project in a temporary, in-memory test DB. No cached scores."""
    from pathlib import Path

    pq = pytest.importorskip("pyarrow.parquet")
    data = Path(__file__).resolve().parents[2] / "data/projects/changchun_default/cache_geoparquet"
    engine, db, _ = scene
    engine._project_versions = {PID: 1}
    engine.get_project_version = lambda pid: engine._project_versions[pid]
    engine._mvt_cache = {}
    engine._parquet_dir = lambda _: tmp_path
    for layer in ("roads", "boundary", "gvi"):
        table = pq.read_table(data / (layer + ".parquet"))
        db.register("sample_rows", table)
        db.execute(f"CREATE OR REPLACE TABLE {layer} AS SELECT * EXCLUDE (geom), "
                   "ST_SetCRS(ST_GeomFromWKB(geom), 'OGC:CRS84') AS geom FROM sample_rows")
        db.unregister("sample_rows")

    with client_for(scene, monkeypatch) as c:
        result = c.post("spatial-syntax/run", json={"project_id": PID, "scope_mode": "full"})
        assert result.status_code == 200, result.text[:300]
        params = {"project_id": PID}
        payload = c.get("analysis-map", params=params).json()
        assert len(payload["points"]) == 447 and sum(p["gvi"] >= 25 for p in payload["points"]) == 42
        assert len(payload["boundary"]) == 1 and len(payload["roads"]) == len(payload["segments"]) == 1062
        assert payload["syntax"]["scope_mode"] == "full" and payload["project_version"] == 2
        params["diagnosis_stamp"] = payload["diagnosis_stamp"]
        confirmation = c.get("analysis-map/check", params=params)
        assert confirmation.status_code == 200
        bounds = db.execute("SELECT ST_XMin(geom), ST_YMin(geom), ST_XMax(geom), ST_YMax(geom) FROM boundary").fetchone()
        export_fixture = tmp_path / "bundled-map.json"
        export_fixture.write_text(json.dumps({"snapshot": payload, "bounds": bounds, "check": confirmation.json()},
                                             allow_nan=False), encoding="utf8")
        print("Analysis fixture:", export_fixture)
