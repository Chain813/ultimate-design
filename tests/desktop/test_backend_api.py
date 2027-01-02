"""Comprehensive FastAPI TestClient Integration Suite for UltimateDESIGN v7.0 Desktop Backend.

Verifies all 7 domain routers:
1. `/api/v1/system`: health, engines, projects (list/create/switch/delete)
2. `/api/v1/assets`: catalog, quality-check, streetview/points
3. `/api/v1/diagnosis`: fused-plots, mpi/compute, spatial-syntax/run, tiles/buildings/14/14011/6018.pbf, binary/gvi, datav/payload
4. `/api/v1/strategy`: stage06/state, stage06/generate/stream, stage07/negotiate/stream (SSE), stage07/matrix, stage08/landuse-sandbox
5. `/api/v1/aigc`: stage10/profile, stage10/before-after, stage15/config, stage15/depth-preview, stage15/polish-prompt, stage15/render
6. `/api/v1/delivery`: stage09/state, stage11/phasing, stage12/export-docx, stage13/drawings, stage13/export-dxf, stage16/skills, stage16/hearing/stream
7. `/api/v1/copilot`: chat/stream (SSE), history

Also asserts `SKILLS.md` Part 9: `data/rag_knowledge.json` exists and is 100% byte-for-byte unmodified after all API operations.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) in sys.path:
    sys.path.remove(str(_REPO_ROOT))
sys.path.insert(0, str(_REPO_ROOT))
if "desktop" in sys.modules:
    _d_mod = sys.modules["desktop"]
    _d_loc = str(getattr(_d_mod, "__file__", "") or getattr(_d_mod, "__path__", ""))
    if "tests" in _d_loc:
        del sys.modules["desktop"]

from fastapi.testclient import TestClient
import pytest

from desktop.backend.main import app
from src.config.paths import DATA_FILES, ROOT_DIR


def _compute_file_sha256(path: Path) -> str:
    assert path.exists(), f"Critical file missing: {path}"
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _parse_sse_events(raw_text: str) -> list[dict]:
    """Parse SSE response body into a list of JSON payloads from `data: ...` lines."""
    events: list[dict] = []
    for line in raw_text.splitlines():
        s = line.strip()
        if s.startswith("data:"):
            payload_str = s[len("data:") :].strip()
            if payload_str and payload_str != "[DONE]":
                try:
                    obj = json.loads(payload_str)
                    if isinstance(obj, dict):
                        events.append(obj)
                except Exception:
                    pass
    return events


@pytest.fixture(scope="module")
def rag_baseline_state() -> dict[str, object]:
    rag_path = Path(DATA_FILES["rag"])
    assert rag_path.exists(), "data/rag_knowledge.json must exist before running API tests"
    raw = rag_path.read_bytes()
    data = json.loads(raw.decode("utf-8"))
    return {
        "path": rag_path,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "size": len(raw),
        "count": len(data) if isinstance(data, dict) else 0,
    }


@pytest.fixture(scope="module")
def client() -> TestClient:
    with TestClient(app) as tc:
        yield tc


def test_01_system_health_engines_and_projects(
    client: TestClient,
    rag_baseline_state: dict,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.core import spatial_engine_v2 as spatial
    from src.core.runtime_adapter import get_active_project_id, set_active_project_id

    # 1. /api/v1/system/health
    r_health = client.get("/api/v1/system/health")
    assert r_health.status_code == 200
    h_data = r_health.json()
    assert h_data["status"] == "ok"
    from src.__version__ import __version__

    assert h_data["version"] == __version__
    assert isinstance(h_data.get("llm_configured"), bool)
    assert h_data.get("mode") in ("online", "unconfigured")
    assert h_data["rag_protected"] is True

    # 2. /api/v1/system/engines
    r_eng = client.get("/api/v1/system/engines")
    assert r_eng.status_code == 200
    e_data = r_eng.json()
    assert e_data["status"] == "ok"
    assert e_data["rag_protected"] is True
    assert e_data["rag_chunks"] == rag_baseline_state["count"]
    assert "stages" in e_data and len(e_data["stages"]) == 17

    # 3. /api/v1/system/projects (GET -> POST -> switch back -> DELETE) in isolated project root
    # so parallel xdist workers never observe transient active_project_id changes on shared registry.json.
    prev_pid = get_active_project_id()
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path))
    iso_engine = spatial.SpatialEngineV2(tmp_path / "projects")
    monkeypatch.setattr(spatial, "get_spatial_engine_v2", lambda: iso_engine)
    try:
        r_proj = client.get("/api/v1/system/projects")
        assert r_proj.status_code == 200
        p_data = r_proj.json()
        assert p_data["status"] == "ok"
        assert isinstance(p_data["projects"], list)
        assert any((p.get("project_id") or p.get("id")) == "changchun_default" for p in p_data["projects"])

        # Create temporary project, verify RAG untouched, then switch back & delete
        temp_pid = "pytest_temp_urban_proj"
        r_create = client.post(
            "/api/v1/system/projects",
            json={"project_id": temp_pid, "name": "自动化测试更新基地", "city": "测试市", "switch": True},
        )
        assert r_create.status_code == 200
        assert r_create.json()["rag_protected"] is True

        r_switch_back = client.post("/api/v1/system/projects/changchun_default/switch")
        assert r_switch_back.status_code == 200
        assert r_switch_back.json()["active_project_id"] == "changchun_default"

        r_del = client.delete(f"/api/v1/system/projects/{temp_pid}")
        assert r_del.status_code == 200
        assert r_del.json()["rag_protected"] is True
    finally:
        set_active_project_id(prev_pid, clear_cache=False)
        for conn in iso_engine._connections.values():
            conn.close()


def test_02_assets_catalog_quality_and_streetview(client: TestClient) -> None:
    # 1. /api/v1/assets/catalog
    r_cat = client.get("/api/v1/assets/catalog")
    assert r_cat.status_code == 200
    cat_data = r_cat.json()
    assert cat_data["status"] == "ok"
    assert len(cat_data["categories"]) == 16
    assert "readiness" in cat_data

    # 2. /api/v1/assets/quality-check
    r_qc = client.post("/api/v1/assets/quality-check")
    assert r_qc.status_code == 200
    qc_data = r_qc.json()
    assert qc_data["status"] == "ok"
    assert qc_data["total"] == 16
    assert isinstance(qc_data["items"], list)

    # 3. /api/v1/assets/streetview/points (supports both local dataset and clean BYOK CI environments)
    r_sv = client.get("/api/v1/assets/streetview/points")
    assert r_sv.status_code == 200
    sv_data = r_sv.json()
    assert sv_data["status"] == "ok"
    assert isinstance(sv_data["points"], list)
    assert "baidu_portal_url" in sv_data
    if sv_data["count"] > 0:
        first_pt = sv_data["points"][0]
        assert "gvi" in first_pt and "svf" in first_pt and "image_urls" in first_pt


def test_03_diagnosis_fused_plots_mpi_syntax_mvt_binary_and_datav(client: TestClient) -> None:
    # 1. /api/v1/diagnosis/fused-plots
    r_fp = client.get("/api/v1/diagnosis/fused-plots")
    assert r_fp.status_code == 200
    fp_data = r_fp.json()
    assert fp_data["status"] == "ok"
    assert fp_data["count"] >= 1
    assert isinstance(fp_data["plots"], list)
    assert fp_data["geojson"]["type"] == "FeatureCollection"

    # 2. /api/v1/diagnosis/mpi/compute
    r_mpi = client.post(
        "/api/v1/diagnosis/mpi/compute",
        json={"project_id": fp_data["active_project_id"], "weights": {"w_poi": 45.0, "w_soc": 30.0, "w_env": 25.0}},
    )
    assert r_mpi.status_code == 200
    mpi_data = r_mpi.json()
    # The bundled footprints have incomplete floor evidence; display heights cannot fill in scores.
    # The fully observed positive case lives in test_scores_bound_to_observations_and_project.
    assert mpi_data["status"] == "missing_data" and mpi_data["missing_layers"] == []
    assert mpi_data["missing_metrics"] == ["avg_floor"] and not mpi_data["simulated"]
    assert mpi_data["ranking"] == mpi_data["mpi_ranking"] == mpi_data["eligible_scores"] == []
    assert mpi_data["top_score"] is None and mpi_data["comparable"] is False
    assert len(mpi_data["incomplete"]) == fp_data["count"] > 0
    assert {p["plot_id"] for p in mpi_data["incomplete"]} == {p["plot_id"] for p in fp_data["plots"]}
    for plot in mpi_data["incomplete"]:
        assert plot["missing_metrics"] == ["avg_floor"] and plot["avg_floor"] is None
        assert plot["floor_samples"] < plot["bldg_count"]
        assert plot["rank"] is None and plot["mpi_score"] is None

    # 3. /api/v1/diagnosis/spatial-syntax/run
    r_syn = client.post("/api/v1/diagnosis/spatial-syntax/run")
    assert r_syn.status_code == 200
    syn_data = r_syn.json()
    assert syn_data["status"] == "ok"
    assert "summary" in syn_data

    # 4. /api/v1/diagnosis/tiles/buildings/14/14011/6018.pbf
    r_tile = client.get("/api/v1/diagnosis/tiles/buildings/14/14011/6018.pbf")
    assert r_tile.status_code == 200
    assert "application/vnd.mapbox-vector-tile" in r_tile.headers.get("content-type", "")
    assert isinstance(r_tile.content, bytes)

    # 5. /api/v1/diagnosis/binary/gvi
    r_bin = client.get("/api/v1/diagnosis/binary/gvi")
    assert r_bin.status_code == 200
    assert "application/octet-stream" in r_bin.headers.get("content-type", "")
    assert len(r_bin.content) >= 4

    # 6. /api/v1/diagnosis/datav/payload
    r_dv = client.get("/api/v1/diagnosis/datav/payload")
    assert r_dv.status_code == 200
    dv_data = r_dv.json()
    assert isinstance(dv_data, dict)
    assert "hud" in dv_data or "status" in dv_data


def _stream_fixture_target(client, monkeypatch, router):
    """Pin a lock to a real parcel in the bundled test project without persisting it."""
    from src.engines import rag_engine

    features = client.get("/api/v1/diagnosis/fused-plots")
    assert features.status_code == 200
    data = features.json()
    assert data["active_project_id"] == "changchun_default"
    parcel = next(p for p in data["plots"] if p.get("plot_id") is not None and p.get("name"))
    read = router.load_stage_output

    def with_lock(stage, key, default=None):
        if (stage, key) == ("04", "target_plot"):
            return parcel
        return read(stage, key, default)

    monkeypatch.setattr(router, "load_stage_output", with_lock)
    monkeypatch.setattr(rag_engine, "retrieve_rag_context", lambda *a, **kw: [(0.75, "Fixture clause", "Fixture source")])
    return {"project_id": data["active_project_id"], "target_plot_id": str(parcel["plot_id"]),
            "target_plot_name": parcel["name"]}


def test_04_strategy_stage06_stage07_negotiate_sse_and_stage08_sandbox(client: TestClient, monkeypatch) -> None:
    from desktop.backend.routers import strategy_plan

    # 0. When LLM is unconfigured, SSE endpoints honestly return 400 (zero offline fallback)
    monkeypatch.setattr(strategy_plan, "is_llm_configured", lambda: False)
    assert client.post("/api/v1/strategy/stage06/generate/stream", json={"section": "design_concept"}).status_code == 400
    assert client.post("/api/v1/strategy/stage07/negotiate/stream", json={"rounds": 1}).status_code == 400

    # Mock live LLM for happy-path API contract verification
    monkeypatch.setattr(strategy_plan, "is_llm_configured", lambda: True)
    monkeypatch.setattr(
        strategy_plan,
        "call_llm_engine_stream",
        lambda **kwargs: iter(["# 总体规划定位\n", "聚焦长春水产大市场微更新，严控 FAR≤1.4 与历史视廊限高。"]),
    )
    monkeypatch.setattr(
        strategy_plan,
        "call_llm_engine",
        lambda **kwargs: "【思考过程】核查控规红线与民生诉求。\n【正式回复】长春水产大市场应严守 FAR≤1.4、限高≤18m 与 25% 绿地率底线。",
    )

    # 1. Stage 06 state & SSE generate stream
    scope = _stream_fixture_target(client, monkeypatch, strategy_plan)
    r_s06 = client.get("/api/v1/strategy/stage06/state", params=scope)
    assert r_s06.status_code == 200
    assert r_s06.json()["status"] == "ok"

    r_s06_stream = client.post(
        "/api/v1/strategy/stage06/generate/stream",
        json={**scope, "section": "design_concept"},
    )
    assert r_s06_stream.status_code == 200
    s06_events = _parse_sse_events(r_s06_stream.text)
    assert any((e.get("type") or e.get("event")) == "done" for e in s06_events)

    # 2. /api/v1/strategy/stage07/negotiate/stream (SSE)
    r_neg = client.post(
        "/api/v1/strategy/stage07/negotiate/stream",
        json={
            **scope,
            "topic": "长春水产大市场历史视廊控高、15分钟社区净菜配套与文商旅活化协商",
            "rounds": 3,
            "weights": {"gov": 0.4, "resident": 0.3, "dev": 0.3},
        },
    )
    assert r_neg.status_code == 200
    assert "text/event-stream" in r_neg.headers.get("content-type", "")
    events = _parse_sse_events(r_neg.text)
    event_types = {e.get("type") or e.get("event") for e in events}
    assert "round_start" in event_types
    assert "agent_speech" in event_types
    assert "round_consensus" in event_types
    assert "final_summary" in event_types

    # This fixture contains prose only. No numeric consensus or radar may be fabricated.
    consensus_ev = next(e for e in events if (e.get("type") or e.get("event")) == "round_consensus")
    assert "dimensions" not in consensus_ev
    assert consensus_ev["scores"] == {} and consensus_ev["overall_consensus"] is None
    final = next(e for e in events if e["type"] == "final_summary")
    assert not final["consensus_radar"] and not final["voting_scores"]
    assert all(final[k] == value for k, value in scope.items())
    speech_ev = next(e for e in events if (e.get("type") or e.get("event")) == "agent_speech")
    assert len(speech_ev.get("rag_citations", [])) >= 1

    # 3. /api/v1/strategy/stage07/matrix
    r_mat = client.get("/api/v1/strategy/stage07/matrix", params=scope)
    assert r_mat.status_code == 200
    assert len(r_mat.json()["rows"]) >= 3

    # 4. /api/v1/strategy/stage08/landuse-sandbox (GET & PUT)
    # Exercise a known-compliant scenario against explicit, synthetic limits.
    target = strategy_plan._resolve_target_plot()
    site_config = strategy_plan.get_site_config() or {}
    monkeypatch.setattr(strategy_plan, "_resolve_target_plot", lambda: {**target, "far_max": 1.4})
    monkeypatch.setattr(strategy_plan, "get_site_config", lambda: {
        **site_config, "regulatory_limits": {"district_green_min_pct": 15.0},
    })
    r_sb_get = client.get("/api/v1/strategy/stage08/landuse-sandbox")
    assert r_sb_get.status_code == 200
    assert "gfa_balance" in r_sb_get.json()

    r_sb_put = client.put(
        "/api/v1/strategy/stage08/landuse-sandbox",
        json={
            "commercial": 24.0,
            "residential": 36.0,
            "green_open": 18.0,
            "public_facility": 10.0,
            "cultural_heritage": 7.0,
            "target_far": 1.35,
        },
    )
    assert r_sb_put.status_code == 200
    sb_data = r_sb_put.json()
    assert sb_data["status"] == "ok"
    assert sb_data["compliance"]["far_compliant"] is True
    assert sb_data["compliance"]["green_compliant"] is True
    assert len(sb_data["echarts_pie"]) == 6


def test_05_aigc_stage10_and_stage15(client: TestClient, monkeypatch) -> None:
    import time
    from PIL import Image
    from desktop.backend.routers import detail_aigc
    from src.engines.gemini_image_engine import GeminiImageResult

    # 1. /api/v1/aigc/stage10/profile
    r_p10 = client.get("/api/v1/aigc/stage10/profile")
    assert r_p10.status_code == 200
    p10_data = r_p10.json()
    assert p10_data["status"] == "ok"
    # No verified cohort score on the demo. Keep the four measured axes, not a fabricated MPI.
    tp = p10_data["target_plot"]
    assert tp["mpi"] is tp["mpi_score"] is None
    axes = {
        "绿视率 (GVI)": "gvi_mean", "天空开敞度 (SVF)": "svf_mean",
        "界面围合度": "enclosure_mean", "POI 活力密度": "poi_count",
    }
    metrics = p10_data["radar_metrics"]
    assert len(metrics) == len(axes)
    assert {axis["dimension"] for axis in metrics} == set(axes)
    for axis in metrics:
        assert axis["raw"] is not None and axis["raw"] == tp[axes[axis["dimension"]]]
        assert 0 <= axis["value"] <= 100
    # A verified zero must still produce a fifth axis. Scope verification is covered separately.
    with monkeypatch.context() as scoped:
        scoped.setattr(detail_aigc, "resolve_project_plot", lambda *_: ({**tp, "mpi": 0, "mpi_score": 0}, []))
        profile = client.get("/api/v1/aigc/stage10/profile")
        assert profile.status_code == 200
        assert profile.json()["radar_metrics"] == [{"dimension": "MPI 更新潜力", "value": 0, "raw": 0}, *metrics]
    assert "statutory_redlines" in p10_data
    assert "before_after" in p10_data

    # 2. /api/v1/aigc/stage15/config
    r_c15 = client.get("/api/v1/aigc/stage15/config")
    assert r_c15.status_code == 200
    c15_data = r_c15.json()
    assert c15_data["status"] == "ok"
    assert len(c15_data["styles"]) == 6
    expected_styles = {
        "历史街区修缮",
        "现代商业活力街区",
        "生态海绵绿轴",
        "工业遗产文创园",
        "混合TOD社区",
        "寒地全季漫步街区",
    }
    assert {s["name"] for s in c15_data["styles"]} == expected_styles

    # 3. /api/v1/aigc/stage15/polish-prompt
    r_pol = client.post(
        "/api/v1/aigc/stage15/polish-prompt",
        json={
            "description": "保留大跨度工业桁架，植入新中式滨水文旅客厅与全季阳光连廊",
            "strategy_styles": ["工业遗产文创园", "寒地全季漫步街区"],
        },
    )
    assert r_pol.status_code == 200
    pol_data = r_pol.json()
    assert pol_data["status"] == "ok"
    assert "masterpiece" in pol_data["prompt_en"].lower()
    assert len(pol_data["negative_prompt"]) > 20

    # 4. /api/v1/aigc/stage15/depth-preview & /render
    r_dp = client.post(
        "/api/v1/aigc/stage15/depth-preview",
        json={"mode": "white_model", "view_preset": "birdseye_sw", "width": 512, "height": 384},
    )
    assert r_dp.status_code == 200
    assert Path(r_dp.json()["file_path"]).exists()

    # Unconfigured provider rejects honestly with HTTP 400 (no fake offline fallback)
    monkeypatch.setattr(detail_aigc, "is_gemini_image_configured", lambda: False)
    monkeypatch.setattr(detail_aigc, "_check_sd_webui_status", lambda: {"online": False, "url": "http://127.0.0.1:7860", "models": [], "mode": "offline"})
    r_unconf = client.post(
        "/api/v1/aigc/stage15/render",
        json={"prompt": pol_data["prompt_en"], "strategy_style": "工业遗产文创园", "width": 512, "height": 384},
    )
    assert r_unconf.status_code == 400

    # Mock live Gemini image engine for happy-path render verification
    monkeypatch.setattr(detail_aigc, "is_gemini_image_configured", lambda: True)
    monkeypatch.setattr(
        "src.engines.gemini_image_engine.GeminiImageEngine.generate",
        lambda self, prompt, **kwargs: GeminiImageResult(
            image=Image.new("RGB", (128, 96), (100, 130, 160)),
            model=self.model,
            interaction_id="inter_api_smoke_1",
            generation_mode=kwargs.get("generation_mode", "gis_guided"),
            aspect_ratio=kwargs.get("aspect_ratio", "16:9"),
            image_size=kwargs.get("image_size", "1K"),
        ),
    )

    r_ren = client.post(
        "/api/v1/aigc/stage15/render",
        json={"prompt": pol_data["prompt_en"], "strategy_style": "工业遗产文创园", "width": 512, "height": 384},
    )
    assert r_ren.status_code == 200
    assert "job_id" in r_ren.json()
    job_id = r_ren.json()["job_id"]
    deadline = time.time() + 5.0
    while time.time() < deadline:
        j = detail_aigc.get_job_manager().get_job(job_id)
        if j and j.get("status") in ("succeeded", "failed"):
            break
        time.sleep(0.05)
    assert Path(r_ren.json()["output_path"]).exists()


def test_06_delivery_stage11_stage12_stage13_and_stage16(client: TestClient, monkeypatch) -> None:
    import uuid
    from desktop.backend.routers import delivery_skills
    run_tag = uuid.uuid4().hex[:8]

    # Unconfigured Stage 09 & Stage 16 streams reject honestly with HTTP 400
    monkeypatch.setattr(delivery_skills, "is_llm_configured", lambda: False)
    assert client.post("/api/v1/delivery/stage09/generate/stream", json={"section": "traffic_system"}).status_code == 400
    assert client.post("/api/v1/delivery/stage16/hearing/stream", json={}).status_code == 400

    # Mock live LLM for happy-path Stage 09 & Stage 16 verification
    monkeypatch.setattr(delivery_skills, "is_llm_configured", lambda: True)
    monkeypatch.setattr(
        delivery_skills,
        "call_llm_engine_stream",
        lambda **kwargs: iter(["# 道路交通专项规划\n", "优化慢行微循环，人行道净宽不小于 3.5m。"]),
    )
    monkeypatch.setattr(
        delivery_skills,
        "call_llm_engine",
        lambda **kwargs: json.dumps(
            {
                "dialogue": [
                    {"role": "居民代表", "text": "应严守历史视廊限高与社区日照要求。", "satisfaction": 72},
                    {"role": "开发运营商", "text": "同意退台并利用地下空间平衡资金。", "satisfaction": 78},
                    {"role": "注册规划师", "text": "锁定阶梯限高与公共绿地配建红线。", "satisfaction": 86},
                ],
                "reasoning": "三方在法定控规与民生保障框架下达成共识。",
            },
            ensure_ascii=False,
        ),
    )

    # 0. Stage 09 state & SSE stream
    r_s09 = client.get("/api/v1/delivery/stage09/state")
    assert r_s09.status_code == 200
    r_s09_stream = client.post(
        "/api/v1/delivery/stage09/generate/stream",
        json={"section": "traffic_system"},
    )
    assert r_s09_stream.status_code == 409  # No explicit project and locked parcel: never infer a target.

    # 1. /api/v1/delivery/stage11/phasing
    r_ph = client.get("/api/v1/delivery/stage11/phasing")
    assert r_ph.status_code == 200
    ph_data = r_ph.json()
    assert ph_data["status"] == "ok"
    assert len(ph_data["phases"]) == 3
    assert len(ph_data["echarts_gantt"]) >= 5
    assert len(ph_data["classification_table"]) >= 1

    # 2. /api/v1/delivery/stage12/state & /export-docx
    r_s12 = client.get("/api/v1/delivery/stage12/state")
    assert r_s12.status_code == 200
    assert len(r_s12.json()["chapters"]) == 9

    r_docx = client.post(
        "/api/v1/delivery/stage12/export-docx",
        json={
            "filename": f"pytest_statutory_guideline_{run_tag}.docx",
            "content": "## 第一章 总则\n本导则控制容积率不超过 1.4，建筑限高 9-18m，绿地率不少于 25%。",
        },
    )
    assert r_docx.status_code == 200
    docx_data = r_docx.json()
    assert docx_data["status"] == "ok"
    docx_path = Path(docx_data["file_path"])
    assert docx_path.exists() and docx_path.stat().st_size > 1000
    docx_path.unlink(missing_ok=True)

    # 3. /api/v1/delivery/stage13/drawings, /compose-a3, /export-dxf & /compile-report
    r_drw = client.get("/api/v1/delivery/stage13/drawings")
    assert r_drw.status_code == 200
    assert len(r_drw.json()["catalog"]) >= 15

    r_a3 = client.post(
        "/api/v1/delivery/stage13/compose-a3",
        json={"drawing_number": "DR-004", "title": "现状区位与规划范围图"},
    )
    assert r_a3.status_code == 200
    a3_path = Path(r_a3.json()["file_path"])
    assert a3_path.exists()
    a3_path.unlink(missing_ok=True)

    r_dxf = client.post(
        "/api/v1/delivery/stage13/export-dxf",
        json={"filename": f"pytest_statutory_plan_AC1021_{run_tag}.dxf", "max_buildings": 250},
    )
    assert r_dxf.status_code == 200
    dxf_data = r_dxf.json()
    assert dxf_data["status"] == "ok"
    assert dxf_data["acad_version"] == "AC1021"
    assert dxf_data["codepage"] == "UTF-8"
    assert dxf_data["encoding"] == "utf-8"
    dxf_path = Path(dxf_data["file_path"])
    assert dxf_path.exists()
    from src.utils.vector_exporter import read_dxf_with_declared_encoding
    ver, cp, _codec, dxf_text = read_dxf_with_declared_encoding(dxf_path)
    assert ver == "AC1021" and cp == "UTF-8" and "$ACADVER" in dxf_text[:1000]
    dxf_path.unlink(missing_ok=True)

    from time import monotonic, sleep
    from docx import Document
    from desktop.backend.routers import delivery_skills

    monkeypatch.setattr(
        delivery_skills,
        "run_light_pipeline",
        lambda **_: ({"01": "已完成阶段内容"}, delivery_skills.generate_official_word_doc("项目说明书", "已完成阶段内容")),
    )
    r_rep = client.post(
        "/api/v1/delivery/stage13/compile-report",
        json={"mode": "light"},
    )
    assert r_rep.status_code == 200
    assert "job_id" in r_rep.json()
    assert "download_url" not in r_rep.json()
    until = monotonic() + 5
    while monotonic() < until:
        report_job = delivery_skills.get_job_manager().get_job(r_rep.json()["job_id"])
        if report_job["status"] in ("succeeded", "failed", "cancelled"):
            break
        sleep(0.02)
    assert report_job["status"] == "succeeded", report_job["error"]
    doc = Document(report_job["result"]["output_path"])
    assert any("已完成阶段内容" in paragraph.text for paragraph in doc.paragraphs)

    # 4. /api/v1/delivery/stage16/skills & /hearing/stream
    r_sk = client.get("/api/v1/delivery/stage16/skills")
    assert r_sk.status_code == 200
    sk_data = r_sk.json()
    assert sk_data["status"] == "ok"
    assert sk_data["parts_count"] >= 12  # Parts 0 through 11
    assert len(sk_data["scenarios"]) >= 3

    scope = _stream_fixture_target(client, monkeypatch, delivery_skills)
    r_hear = client.post("/api/v1/delivery/stage16/hearing/stream", json=scope)
    assert r_hear.status_code == 200
    hear_events = _parse_sse_events(r_hear.text)
    assert any((e.get("type") or e.get("event")) == "hearing_verdict" for e in hear_events)
    verdict = hear_events[-1]
    assert verdict["project_id"] == scope["project_id"] and verdict["target_plot_id"] == scope["target_plot_id"]
    assert verdict["consensus_index"] == 78.7 and verdict["passed"] is True


def test_07_copilot_chat_stream_and_rag_integrity(client: TestClient, rag_baseline_state: dict, monkeypatch) -> None:
    from desktop.backend.routers import copilot

    # 0. Unconfigured Copilot rejects honestly with HTTP 400 (no fake offline reply)
    monkeypatch.setattr(copilot, "is_llm_configured", lambda: False)
    r_unconf = client.post(
        "/api/v1/copilot/chat/stream",
        json={"message": "测试未配置模型"},
    )
    assert r_unconf.status_code == 400

    # 1. /api/v1/copilot/chat/stream (SSE with mocked live LLM)
    monkeypatch.setattr(copilot, "is_llm_configured", lambda: True)
    monkeypatch.setattr(
        copilot,
        "call_llm_engine_stream",
        lambda **kwargs: iter([
            "结合当前项目与混合 RAG 法规检索结果：",
            "长春水产大市场更新地块控制容积率 FAR≤1.4，建筑限高 9-18m，绿地率≥25%。",
        ]),
    )
    r_chat = client.post(
        "/api/v1/copilot/chat/stream",
        json={
            "message": "长春水产大市场更新项目的法定容积率、建筑限高和绿地率底线是多少？",
            "active_stage": "07",
        },
    )
    assert r_chat.status_code == 200
    assert "text/event-stream" in r_chat.headers.get("content-type", "")
    events = _parse_sse_events(r_chat.text)
    assert any(e.get("type") == "citations" for e in events)
    assert any(e.get("type") == "done" for e in events)
    done_ev = next(e for e in events if e.get("type") == "done")
    assert len(done_ev.get("content", "")) > 40

    # 2. Assert `data/rag_knowledge.json` exists and is 100% unmodified after all API tests!
    rag_path: Path = rag_baseline_state["path"]
    assert rag_path.exists(), "data/rag_knowledge.json was deleted!"
    after_sha256 = _compute_file_sha256(rag_path)
    after_size = rag_path.stat().st_size
    assert after_sha256 == rag_baseline_state["sha256"], "data/rag_knowledge.json content was modified!"
    assert after_size == rag_baseline_state["size"], "data/rag_knowledge.json file size changed!"


def test_08_spa_root_and_built_assets_return_200(client: TestClient) -> None:
    """Guard against static mount shadowing `/assets/index-*.js` or `.css`."""
    import re

    r_root = client.get("/")
    assert r_root.status_code == 200
    if "<div id=\"root\">" in r_root.text:
        js_match = re.search(r'src="([^"]+\.js)"', r_root.text)
        css_match = re.search(r'href="([^"]+\.css)"', r_root.text)
        assert js_match is not None, "Built SPA index.html missing JS bundle reference"
        assert css_match is not None, "Built SPA index.html missing CSS bundle reference"
        r_js = client.get(js_match.group(1).lstrip("."))
        r_css = client.get(css_match.group(1).lstrip("."))
        assert r_js.status_code == 200 and len(r_js.content) > 10000
        assert r_css.status_code == 200 and len(r_css.content) > 1000
