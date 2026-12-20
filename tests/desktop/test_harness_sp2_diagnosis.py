"""Offline tests for SP2 quantitative S2 diagnosis (syntax R800/choice_norm + GVI + AHP-MPI + buffer)."""
from __future__ import annotations

import json
from unittest.mock import patch

import pytest

from desktop.backend.harness_sp2.s2_quantitative import (
    S2_QUANT_REV,
    explain_diagnosis_with_deepseek,
    run_quantitative_diagnosis,
)
from src.core import runtime_adapter, spatial_engine_v2 as spatial


def _make_diag_project(tmp_path, monkeypatch):
    pid = "sp2_diag_site"
    engine = spatial.SpatialEngineV2(tmp_path / "projects")
    reg = engine._ensure_registry()
    reg["projects"][pid] = {"project_id": pid}
    reg["active_project_id"] = pid
    engine._write_registry(reg)
    engine._project_dir(pid)
    monkeypatch.setattr(runtime_adapter, "_ACTIVE_PROJECT_ID", pid)

    db = engine._get_connection(pid)
    db.execute("""
        CREATE TABLE boundary AS
            SELECT 1 AS id, 'scope' AS name, ST_MakeEnvelope(104.080, 30.665, 104.090, 30.675) AS geom;
        CREATE TABLE roads AS
            SELECT 1 AS road_id, '高整合低绿街' AS name, ST_GeomFromText('LINESTRING(104.081 30.670, 104.085 30.670)') AS geom
            UNION ALL
            SELECT 2 AS road_id, '高绿荫街' AS name, ST_GeomFromText('LINESTRING(104.081 30.672, 104.085 30.672)') AS geom
            UNION ALL
            SELECT 3 AS road_id, '缺样点街' AS name, ST_GeomFromText('LINESTRING(104.081 30.668, 104.085 30.668)') AS geom;
        CREATE TABLE road_syntax_v2 AS
            SELECT 1 AS road_id, '高整合低绿街' AS name, 'user' AS data_source, 9.5 AS int_r800, 0.88 AS choice_norm, 6.0 AS connectivity,
                   ST_GeomFromText('LINESTRING(104.081 30.670, 104.085 30.670)') AS geom
            UNION ALL
            SELECT 2 AS road_id, '高绿荫街' AS name, 'user' AS data_source, 6.2 AS int_r800, 0.42 AS choice_norm, 4.0 AS connectivity,
                   ST_GeomFromText('LINESTRING(104.081 30.672, 104.085 30.672)') AS geom
            UNION ALL
            SELECT 3 AS road_id, '缺样点街' AS name, 'user' AS data_source, 7.1 AS int_r800, 0.50 AS choice_norm, 3.0 AS connectivity,
                   ST_GeomFromText('LINESTRING(104.081 30.668, 104.085 30.668)') AS geom
            UNION ALL
            SELECT 4 AS road_id, '缓冲外街' AS name, 'user' AS data_source, 8.8 AS int_r800, 0.72 AS choice_norm, 5.0 AS connectivity,
                   ST_GeomFromText('LINESTRING(104.081 30.6756, 104.085 30.6756)') AS geom;
        CREATE TABLE gvi AS
            SELECT 1 AS point_id, 8.5 AS gvi, 42.0 AS svf, ST_GeomFromText('POINT(104.083 30.67002)') AS geom
            UNION ALL
            SELECT 2 AS point_id, 28.0 AS gvi, 24.0 AS svf, ST_GeomFromText('POINT(104.083 30.67202)') AS geom;
        CREATE TABLE fused_plots AS
            SELECT 101 AS plot_id, '老旧市场地块' AS name, 74.5 AS mpi_score,
                   ST_MakeEnvelope(104.082, 30.669, 104.084, 30.671) AS geom
            UNION ALL
            SELECT 102 AS plot_id, '待测地块' AS name, NULL::DOUBLE AS mpi_score,
                   ST_MakeEnvelope(104.086, 30.669, 104.088, 30.671) AS geom;
        CREATE TABLE stage_bus(stage_code VARCHAR, key VARCHAR, payload_json VARCHAR);
    """)
    rev = db.execute("SELECT md5(md5(ST_AsWKB(geom))) FROM boundary").fetchone()[0]
    db.execute("INSERT INTO stage_bus VALUES ('00','layer_source_boundary',?)", [json.dumps(dict(origin="explicit_import", count=1, revision=rev))])
    db.execute("INSERT INTO stage_bus VALUES ('00','layer_source_roads',?)", [json.dumps(dict(origin="explicit_import", file="r.geojson", count=3))])
    db.execute("INSERT INTO stage_bus VALUES ('00','layer_source_gvi',?)", [json.dumps(dict(origin="explicit_import", file="g.geojson", count=2))])
    return engine, pid, rev, engine.get_project_version(pid), db


def test_quantitative_s2_screens_syntax_gvi_mpi_and_never_substitutes_missing_with_zero(tmp_path, monkeypatch):
    engine, pid, rev, ver, db = _make_diag_project(tmp_path, monkeypatch)
    try:
        res = run_quantitative_diagnosis(engine, pid, rev, ver, buffer_m=0.0, top_pct=35.0, low_gvi_pct=15.0)
        assert res["status"] == "ok"
        assert res["operator_rev"] == S2_QUANT_REV
        assert res["analysis_scope"]["analysis_only"] is True
        assert res["analysis_scope"]["is_buffered"] is False
        # 3 roads inside strict boundary (road 4 is ~66m north outside boundary)
        assert res["metrics"]["road_count"] == 3
        assert res["metrics"]["priority_road_count"] == 1
        assert res["metrics"]["unknown_road_count"] == 1
        by_label = {r["label"]: r for r in res["roads"]}
        assert by_label["高整合低绿街"]["priority"] is True
        assert by_label["高整合低绿街"]["gvi_pct"] == 8.5
        assert by_label["缺样点街"]["status"] == "insufficient_data"
        assert by_label["缺样点街"]["gvi_pct"] is None
        # Mean GVI computed ONLY over measured roads ((8.5 + 28.0) / 2 = 18.25), NOT divided by 3!
        assert res["metrics"]["mean_gvi_pct"] == 18.25

        # AHP-MPI plots: plot 101 high MPI, plot 102 missing -> None (NOT 0!)
        assert res["metrics"]["plot_count"] == 2
        assert res["metrics"]["high_mpi_count"] == 1
        assert res["metrics"]["mpi_uncomputed_count"] == 1
        assert res["metrics"]["mean_mpi_score"] == 74.5

        # Numbered survey items include priority street + unmeasured street + high MPI plot + uncomputed MPI plot
        assert len(res["survey_items"]) == 4
        assert [s["survey_no"] for s in res["survey_items"]] == [1, 2, 3, 4]
        assert all(len(s["coord"]) == 2 for s in res["survey_items"])

        # Enabling 150m analysis buffer pulls in road 4 ONLY for analysis
        buf_res = run_quantitative_diagnosis(engine, pid, rev, ver, buffer_m=150.0)
        assert buf_res["analysis_scope"]["is_buffered"] is True
        assert buf_res["analysis_scope"]["analysis_only"] is True
        assert buf_res["metrics"]["road_count"] == 4
    finally:
        db.close()


def test_explain_diagnosis_with_deepseek_aliases_and_filters_fabricated_refs(tmp_path, monkeypatch):
    engine, pid, rev, ver, db = _make_diag_project(tmp_path, monkeypatch)
    try:
        receipt = run_quantitative_diagnosis(engine, pid, rev, ver)
    finally:
        db.close()

    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-dummy-sp2-diag-test-0001")
    with patch("http.client.HTTPSConnection") as https:
        resp = https.return_value.getresponse.return_value
        resp.status = 200
        resp.read.return_value = json.dumps({
            "model": "deepseek-chat",
            "usage": {"prompt_tokens": 140, "completion_tokens": 30, "total_tokens": 170},
            "choices": [{
                "message": {
                    "content": json.dumps({
                        "summary": "建议优先踏勘高可达低绿街段，并对缺样点街段补充绿视率采集。",
                        "cited_feature_refs": ["road_1", "plot_1", "hallucinated_road_99"],
                        "cited_clause_ids": [],
                    })
                }
            }],
        }).encode("utf-8")
        out = explain_diagnosis_with_deepseek(receipt, opt_in=True, public_data=True)
        wire = https.return_value.request.call_args.args[2].decode("utf-8")
        # Zero real coordinates or raw feature_refs leaked to remote model
        assert "104.08" not in wire
        assert receipt["roads"][0]["feature_ref"] not in wire
        # Verified aliases remapped cleanly to immutable feature_refs; hallucinated ref dropped
        assert len(out["cited_feature_refs"]) == 2
        assert out["cited_feature_refs"][0] == receipt["roads"][0]["feature_ref"]
        assert out["audit"]["rejected_fabricated_refs"] == ["hallucinated_road_99"]
        assert out["audit"]["post_filter_hallucination_rate"] == 0.0
