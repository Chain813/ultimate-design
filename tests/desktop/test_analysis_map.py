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


def test_map_tile_retired_with_its_project_and_generation(scene, monkeypatch):
    engine, db, registry = scene
    seen = []

    def tile(*args, project_id, **kw):
        seen.append(project_id)
        if len(seen) > 1:
            registry.stamp += 1
        return b"fixture"

    monkeypatch.setattr(engine, "get_mvt_tile", tile)
    route = "tiles/road_syntax_v2/14/14011/6018.pbf"
    with client_for(scene, monkeypatch) as c:
        params = {"project_id": PID, "diagnosis_stamp": "1:1"}
        assert c.get(route, params={**params,"project_id":"other"}).status_code == 409
        assert c.get(route, params={**params,"diagnosis_stamp":"1:2"}).status_code == 409
        assert c.get(route, params=params).content == b"fixture"
        assert c.get(route, params=params).status_code == 409
        assert seen == [PID, PID]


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


def test_basemap_returns_whole_features_and_keeps_unknown_roads_out_of_the_base(scene, monkeypatch):
    engine, db, registry = scene
    prepare(db)
    db.execute("""
        CREATE OR REPLACE TABLE buildings AS SELECT 'not exported' AS hist_name, ST_GeomFromText(wkt) AS geom
            FROM (VALUES
                ('POLYGON ((104 30,104.1 30,104.1 30.1,104 30.1,104 30),(104.03 30.03,104.05 30.03,104.05 30.05,104.03 30.05,104.03 30.03))'),
                ('POLYGON ((106 33,106.1 33,106.1 33.1,106 33.1,106 33))')
            ) t(wkt);
        CREATE TABLE rails AS SELECT ST_GeomFromText('LINESTRING(103 30.03,105 30.03)') geom;
        ALTER TABLE roads ADD COLUMN name VARCHAR DEFAULT '规划道路';
        ALTER TABLE roads ADD COLUMN level INTEGER DEFAULT 2;
        ALTER TABLE road_syntax_v2 ADD COLUMN name VARCHAR DEFAULT '规划道路'
    """)
    saved = {"project_id": PID, "project_version": 1, "diagnosis_stamp": "1:1", "total_segments": 2}
    monkeypatch.setattr(engine, "load_stage_bus_flat", lambda *_: {f"04_{api.SK.SPATIAL_SYNTAX}":saved})
    with client_for(scene,monkeypatch) as c:
        params = {"project_id":PID, "diagnosis_stamp":"1:1", "bounds":"[104.02,30.02,104.06,30.06]"}
        packet=c.get("analysis-map",params={"project_id":PID}).json()
        assert len(packet["segments"])==2 and packet["segments"][0]["planning_label"]
        assert packet["roads"][0]["planning_label"] and packet["roads"][0]["level"]==2
        def context(**options):
            return c.get("analysis-map/context",params={**params,**options})
        out=context()
        assert out.status_code==200, out.text[:240]
        ctx=out.json()
        assert len(ctx["buildings"])==len(ctx["rails"])==1 and ctx["water"]==[]
        polygon=ctx["buildings"][0]
        assert len(polygon["coordinates"])==2 and polygon["coordinates"][0][0]==[104,30]
        assert ctx["rails"][0]["coordinates"][0]==[103,30.03]
        assert "hist_name" not in out.text and "not exported" not in out.text
        assert context(project_id="other").status_code==409
        assert context(bounds="[1,2,1,3]").status_code==422
        monkeypatch.setattr(api,"_CONTEXT_LIMIT",0)
        limited=context().json()
        assert limited["buildings"]==limited["rails"]==[]
        assert set(limited["omitted"])=={"buildings","rails"}
        registry.stamp+=1
        assert context().status_code==409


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
    for layer in ("roads", "boundary", "gvi", "buildings", "water", "rails"):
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
        frame = [125.31567334358, 43.89109498075, 125.36753665642, 43.90917275853]
        context = c.get("analysis-map/context",params={**params, "bounds":json.dumps(frame)})
        assert context.status_code == 200, context.text[:220]
        ctx = context.json()
        assert (len(ctx["buildings"]),len(ctx["water"]),len(ctx["rails"])) == (3080, 5, 78)
        assert ctx["bounds"] == frame and ctx["omitted"] == []
        assert any(g["type"]=="MultiPolygon" for g in ctx["buildings"])
        assert "hist_name" not in context.text
        # Replay the actual solver response and independent receipt in the offscreen main-map test.
        solved = result.json()
        view = {"project_id": PID, "project_version": 2, "fit_source": "boundary",
                "fit_revision": "fixture", "fit_bbox": bounds}
        monkeypatch.setattr(engine, "get_project_viewport", lambda *_: view)
        layers = c.get("fused-plots")
        assert layers.status_code == 200, layers.text[:220]
        receipt = c.get("spatial-syntax/summary").json()
        assert solved["summary"]["diagnosis_stamp"] == layers.json()["diagnosis_stamp"] == receipt["diagnosis_stamp"]
        assert len(solved["geojson"]["features"]) == 1062
        # Supply real context features to the interactive map. These tiles are entirely local.
        import base64
        from collections import OrderedDict
        engine._mvt_cache = OrderedDict()
        engine._mvt_cache_max = 512
        engine._mvt_bounds_use_extent = None
        tiles = {}
        for z in (13, 14, 15):
            factor = 2**z
            tx = int((125.3416+180)/360*factor)
            ty = int((1-math.asinh(math.tan(math.radians(43.9)))/math.pi)*factor/2)
            for x in range(tx-1,tx+2):
                for y in range(ty-1,ty+2):
                    for table in ("roads","buildings","water","rails"):
                        route = f"tiles/{table}/{z}/{x}/{y}.pbf"
                        tile = c.get(route)
                        assert tile.status_code == 200
                        if tile.content:
                            tiles[route] = base64.b64encode(tile.content).decode("ascii")
        assert any(k.startswith("tiles/roads/") for k in tiles)
        syntax_file = tmp_path / "syntax-main.json"
        syntax_file.write_text(json.dumps({"solved": solved, "layers": layers.json(), "receipt": receipt, "tiles": tiles},
                                          allow_nan=False), encoding="utf8")
        print("Main map fixture:", syntax_file)
        export_fixture = tmp_path / "bundled-map.json"
        export_fixture.write_text(json.dumps({"snapshot": payload, "bounds": bounds, "check": confirmation.json(), "context": ctx},
                                             allow_nan=False), encoding="utf8")
        print("Analysis fixture:", export_fixture)
