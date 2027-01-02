"""0->1 Workflow Prerequisite Graph, Live Project Readiness & Workspace State Snapshot.

Defines the single canonical 7-milestone urban planning workflow DAG:
  M0_PROJECT -> M1_REDLINE_VERIFIED -> M2_BASE_GIS -> M3_DIAGNOSIS_LOCKED
  -> M4_STRATEGY_MASSING -> M5_STATUTORY_COMPLIANCE -> M6_AIGC_DELIVERY

Strictly READ-ONLY against `workspace.duckdb`, `project-materials.duckdb`, and
`harness-proposals.duckdb`: NEVER creates directories, initializes databases, or
mutates any file on disk.
"""
from __future__ import annotations

from collections.abc import Sequence
from contextlib import closing
import json
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

import duckdb

from desktop.backend.harness_s5.readonly_mcp import (
    ReadOnlyHarnessMCPServer,
    _main_tables,
)

MilestoneId = Literal[
    "M0_PROJECT",
    "M1_REDLINE_VERIFIED",
    "M2_BASE_GIS",
    "M3_DIAGNOSIS_LOCKED",
    "M4_STRATEGY_MASSING",
    "M5_STATUTORY_COMPLIANCE",
    "M6_AIGC_DELIVERY",
]

MILESTONE_ORDER: tuple[str, ...] = (
    "M0_PROJECT",
    "M1_REDLINE_VERIFIED",
    "M2_BASE_GIS",
    "M3_DIAGNOSIS_LOCKED",
    "M4_STRATEGY_MASSING",
    "M5_STATUTORY_COMPLIANCE",
    "M6_AIGC_DELIVERY",
)

MILESTONE_TITLES: dict[str, str] = {
    "M0_PROJECT": "创建与定位工程",
    "M1_REDLINE_VERIFIED": "划定研究红线",
    "M2_BASE_GIS": "加载现状底图",
    "M3_DIAGNOSIS_LOCKED": "现状诊断与锁地",
    "M4_STRATEGY_MASSING": "策略与强排体块",
    "M5_STATUTORY_COMPLIANCE": "法定红线校核",
    "M6_AIGC_DELIVERY": "空间 AIGC 与交付",
}

VALID_UI_ACTION_KINDS: frozenset[str] = frozenset({
    "open_redline_drawer",
    "import_layer",
    "fetch_base_data",
    "navigate",
    "fly_to",
    "open_plot_drawer",
    "select_target_plot",
    "open_settings",
    "open_data_guide",
    "load_demo_case",
    "send_agent_prompt",
})

# Keep snapshot strictly <= 1,200 tokens (~3 chars/token CJK-safe budget -> <= 3,200 chars).
MAX_SNAPSHOT_CHARS: int = 3_200


def make_ui_action(
    kind: str,
    label: str,
    *,
    primary: bool = False,
    description: str | None = None,
    params: dict[str, Any] | None = None,
    action_id: str | None = None,
) -> dict[str, Any]:
    """Construct a validated `UiAction` matching the shared frontend contract."""
    clean_kind = str(kind or "").strip()
    if clean_kind not in VALID_UI_ACTION_KINDS:
        raise ValueError(f"Unsupported UiAction kind: {clean_kind!r}")
    out: dict[str, Any] = {
        "action_id": str(action_id or f"act_{clean_kind}_{uuid4().hex[:8]}"),
        "kind": clean_kind,
        "label": str(label or clean_kind).strip(),
        "primary": bool(primary),
        "params": dict(params) if isinstance(params, dict) else {},
    }
    if description:
        out["description"] = str(description).strip()
    return out


def make_interactive_card(
    title: str,
    summary: str,
    actions: Sequence[dict[str, Any]],
    *,
    card_type: str = "prerequisite_blocker",
    severity: str = "warning",
    missing_milestone: str | None = None,
    card_id: str | None = None,
) -> dict[str, Any]:
    """Construct a validated `InteractiveCardSpec` matching the shared frontend contract."""
    sev = severity if severity in ("info", "warning", "error", "success") else "warning"
    card: dict[str, Any] = {
        "card_id": str(card_id or f"card_{uuid4().hex[:10]}"),
        "card_type": str(card_type or "prerequisite_blocker"),
        "severity": sev,
        "title": str(title or "").strip(),
        "summary": str(summary or "").strip(),
        "actions": [dict(a) for a in actions if isinstance(a, dict)],
    }
    if missing_milestone:
        card["missing_milestone"] = str(missing_milestone)
    return card


def _safe_json_loads(raw: Any, default: Any = None) -> Any:
    if not isinstance(raw, str) or not raw.strip():
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


def _resolve_project_meta_and_dir(
    project_id: str | None,
    engine: Any = None,
    project_dir: Path | str | None = None,
) -> tuple[str, str, str, Path | None, Any]:
    """Resolve `(project_id, project_name, city, project_dir, engine)` strictly read-only."""
    eng = engine
    if eng is None:
        try:
            from src.core.spatial_engine_v2 import get_spatial_engine_v2

            eng = get_spatial_engine_v2()
        except Exception:
            eng = None

    pid = str(project_id or "").strip()
    if not pid:
        try:
            from src.core.runtime_adapter import get_active_project_id

            pid = str(get_active_project_id() or "changchun_default")
        except Exception:
            pid = "changchun_default"

    proj_name = pid
    city = ""
    resolved_dir: Path | None = Path(project_dir) if project_dir is not None else None

    if eng is not None:
        try:
            projects = eng.list_projects()
            if isinstance(projects, list):
                for p in projects:
                    if isinstance(p, dict) and str(p.get("project_id") or p.get("id") or "") == pid:
                        proj_name = str(p.get("name") or p.get("project_name") or pid)
                        city = str(p.get("city") or "")
                        break
        except Exception:
            pass
        if resolved_dir is None:
            try:
                base_dir = getattr(eng, "projects_root", None) or getattr(eng, "base_dir", None)
                if base_dir is not None:
                    cand = Path(base_dir) / pid
                    if cand.exists():
                        resolved_dir = cand
                elif hasattr(eng, "registry_path"):
                    cand = Path(eng.registry_path).parent / pid
                    if cand.exists():
                        resolved_dir = cand
            except Exception:
                pass

    if resolved_dir is None:
        try:
            from src.config.paths import DATA_DIR

            cand = Path(DATA_DIR) / "projects" / pid
            if cand.exists():
                resolved_dir = cand
        except Exception:
            pass

    if pid == "changchun_default" and proj_name == pid:
        proj_name = "长春示范更新工程"
        city = city or "长春市"

    return pid, proj_name, city, resolved_dir, eng


def _count_table_safe(db: Any, tables: set[str], name: str) -> int:
    if name not in tables:
        return 0
    try:
        row = db.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()
        return int(row[0] or 0) if row else 0
    except Exception:
        return 0


def _read_workspace_facts_ro(
    pid: str,
    engine: Any,
    project_dir: Path | None,
) -> dict[str, Any]:
    """Read table counts, boundary provenance, and stage_bus strictly read-only."""
    facts: dict[str, Any] = {
        "workspace_exists": False,
        "boundary_count": 0,
        "boundary_provenance": {},
        "boundary_revision": None,
        "boundary_equals_demo": False,
        "plots": 0,
        "buildings": 0,
        "roads": 0,
        "road_syntax_v2": 0,
        "fused_mvt_roads": 0,
        "poi": 0,
        "gvi": 0,
        "plot_massing_schemes": 0,
        "stage_bus_keys": set(),
        "completed_stages": set(),
        "locked_target_plot": None,
        "has_syntax_bus": False,
        "has_mpi_bus": False,
        "osm_context_mounted": False,
    }

    def _inspect_conn(db: Any) -> None:
        facts["workspace_exists"] = True
        tables = _main_tables(db)
        facts["boundary_count"] = _count_table_safe(db, tables, "boundary")
        facts["plots"] = _count_table_safe(db, tables, "plots")
        facts["buildings"] = _count_table_safe(db, tables, "buildings")
        facts["roads"] = _count_table_safe(db, tables, "roads")
        facts["road_syntax_v2"] = _count_table_safe(db, tables, "road_syntax_v2")
        facts["fused_mvt_roads"] = _count_table_safe(db, tables, "fused_mvt_roads")
        facts["poi"] = _count_table_safe(db, tables, "poi")
        facts["gvi"] = _count_table_safe(db, tables, "gvi")
        facts["plot_massing_schemes"] = _count_table_safe(db, tables, "plot_massing_schemes")

        if facts["boundary_count"] > 0:
            try:
                rev_row = db.execute(
                    """
                    SELECT md5(string_agg(sig, '' ORDER BY sig))
                    FROM (
                        SELECT md5(ST_AsWKB(geom)) AS sig
                        FROM boundary
                        WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom) AND ST_IsValid(geom)
                    )
                    """
                ).fetchone()
                if rev_row and rev_row[0]:
                    facts["boundary_revision"] = str(rev_row[0])
            except Exception:
                pass

        if "stage_bus" in tables:
            try:
                rows = db.execute(
                    "SELECT stage_code, key, payload_json FROM stage_bus"
                ).fetchall()
                for sc, key, payload_raw in rows:
                    sc_str = str(sc or "").strip()
                    key_str = str(key or "").strip()
                    if sc_str:
                        facts["completed_stages"].add(sc_str)
                        facts["stage_bus_keys"].add(f"{sc_str}_{key_str}")
                    if sc_str == "00" and key_str == "layer_source_boundary":
                        parsed = _safe_json_loads(payload_raw, {})
                        if isinstance(parsed, dict):
                            facts["boundary_provenance"] = parsed
                    elif sc_str == "00" and key_str == "osm_context_meta":
                        parsed = _safe_json_loads(payload_raw, {})
                        if isinstance(parsed, dict) and parsed.get("mounted"):
                            facts["osm_context_mounted"] = True
                    elif sc_str == "04" and key_str == "target_plot":
                        parsed = _safe_json_loads(payload_raw, None)
                        if isinstance(parsed, dict) and parsed.get("plot_id") is not None:
                            facts["locked_target_plot"] = {
                                "plot_id": str(parsed.get("plot_id")),
                                "name": str(parsed.get("name") or f"地块 {parsed.get('plot_id')}"),
                            }
                    elif sc_str in ("03", "04") and key_str in ("spatial_syntax", "spatial_syntax_summary"):
                        parsed = _safe_json_loads(payload_raw, None)
                        if isinstance(parsed, dict) and parsed:
                            facts["has_syntax_bus"] = True
                    elif sc_str == "05" and key_str == "mpi_ranking":
                        parsed = _safe_json_loads(payload_raw, None)
                        if isinstance(parsed, list) and len(parsed) > 0:
                            facts["has_mpi_bus"] = True
                        elif isinstance(parsed, dict) and (parsed.get("ranking") or parsed.get("mpi_ranking")):
                            facts["has_mpi_bus"] = True
            except Exception:
                pass

    # Path 1: reuse already-open live connection cursor from SpatialEngineV2
    live_conn = None
    if engine is not None and hasattr(engine, "_connections"):
        try:
            live_conn = engine._connections.get(pid)
        except Exception:
            live_conn = None

    if live_conn is not None:
        try:
            with closing(live_conn.cursor()) as cur:
                _inspect_conn(cur)
        except Exception:
            live_conn = None

    # Path 2: strictly read-only open via ReadOnlyHarnessMCPServer
    if live_conn is None and project_dir is not None and (project_dir / "workspace.duckdb").is_file():
        try:
            srv = ReadOnlyHarnessMCPServer(project_dir, pid, engine=engine)
            with srv._workspace_ro() as (db, _src):
                if db is not None:
                    _inspect_conn(db)
        except Exception:
            pass

    # Also merge active runtime_state stage_bus for changchun_default if applicable
    if pid == "changchun_default":
        try:
            from src.core.runtime_adapter import get_active_project_id
            from src.workflow.stage_data_bus import get_stage_bus

            if get_active_project_id() == pid:
                bus = get_stage_bus() or {}
                for full_key, val in bus.items():
                    if not isinstance(full_key, str):
                        continue
                    facts["stage_bus_keys"].add(full_key)
                    prefix = full_key.split("_", 1)[0]
                    if len(prefix) == 2 and prefix.isdigit():
                        facts["completed_stages"].add(prefix)
                    if full_key == "04_target_plot" and isinstance(val, dict) and val.get("plot_id") is not None:
                        facts["locked_target_plot"] = {
                            "plot_id": str(val.get("plot_id")),
                            "name": str(val.get("name") or f"地块 {val.get('plot_id')}"),
                        }
                    if full_key in ("04_spatial_syntax", "04_spatial_syntax_summary") and isinstance(val, dict) and val:
                        facts["has_syntax_bus"] = True
                    if full_key == "05_mpi_ranking" and val:
                        facts["has_mpi_bus"] = True
        except Exception:
            pass

    return facts


def _read_materials_counts_ro(pid: str, project_dir: Path | None) -> tuple[int, int, int]:
    """Return `(total, connected, disconnected)` from `project-materials.duckdb` strictly read-only."""
    if project_dir is None:
        return 0, 0, 0
    mat_db = project_dir / "project-materials.duckdb"
    if not mat_db.is_file():
        return 0, 0, 0
    try:
        with closing(duckdb.connect(str(mat_db), read_only=True)) as mdb:
            rows = mdb.execute(
                "SELECT metadata FROM materials WHERE owner = ?",
                [pid],
            ).fetchall()
            total = len(rows)
            connected = 0
            for (meta_raw,) in rows:
                meta = _safe_json_loads(meta_raw, {})
                if isinstance(meta, dict) and meta.get("ai_status") == "connected":
                    connected += 1
            return total, connected, max(0, total - connected)
    except Exception:
        return 0, 0, 0


def _read_harness_activity_ro(pid: str, project_dir: Path | None) -> dict[str, bool]:
    """Check `harness-proposals.duckdb` read-only for massing/statutory/delivery artifacts."""
    out = {
        "has_massing_study": False,
        "has_statutory_check": False,
        "has_delivery_artifact": False,
    }
    if project_dir is None:
        return out
    hp_db = project_dir / "harness-proposals.duckdb"
    if not hp_db.is_file():
        return out
    try:
        with closing(duckdb.connect(str(hp_db), read_only=True)) as db:
            tables = _main_tables(db)
            if "s4_massing_studies" in tables:
                cnt = db.execute(
                    "SELECT COUNT(*) FROM s4_massing_studies WHERE project_id = ?",
                    [pid],
                ).fetchone()[0]
                if int(cnt or 0) > 0:
                    out["has_massing_study"] = True
            if "agent_tool_calls" in tables:
                rows = db.execute(
                    """
                    SELECT DISTINCT tool_name
                    FROM agent_tool_calls
                    WHERE status = 'ok'
                    """
                ).fetchall()
                ok_tools = {str(r[0]) for r in rows}
                if ok_tools & {"evaluate_s4_massing", "optimize_s4_massing_params", "save_s4_massing_study"}:
                    out["has_massing_study"] = True
                if ok_tools & {
                    "check_sunlight_and_fire",
                    "check_three_lines_compliance",
                    "check_planning_rules_and_rag",
                    "evaluate_global_zoning_envelope",
                }:
                    out["has_statutory_check"] = True
                if ok_tools & {
                    "generate_nano_banana_image",
                    "render_a3_board",
                    "export_report_docx",
                    "export_presentation_pptx",
                }:
                    out["has_delivery_artifact"] = True
    except Exception:
        pass
    return out


def _determine_redline_status(pid: str, facts: dict[str, Any]) -> str:
    """Classify redline status into `missing | demo | preset_seed | verified_explicit`."""
    if int(facts.get("boundary_count") or 0) <= 0:
        return "missing"
    prov = facts.get("boundary_provenance") if isinstance(facts.get("boundary_provenance"), dict) else {}
    origin = str(prov.get("origin") or "").strip()
    if pid == "changchun_default" and origin != "explicit_import":
        return "demo"
    if origin == "explicit_import":
        return "verified_explicit"
    if origin == "preset_seed":
        return "preset_seed"
    # Boundary exists in DB without provenance metadata (e.g. demo/seed/legacy)
    return "demo" if pid == "changchun_default" else "preset_seed"


def _actions_for_milestone(
    milestone_id: str,
    *,
    redline_status: str = "missing",
    project_name: str = "",
) -> list[dict[str, Any]]:
    if milestone_id == "M0_PROJECT":
        return [
            make_ui_action(
                "navigate",
                "前往工程总览",
                primary=True,
                params={"studio": "overview"},
            ),
            make_ui_action(
                "load_demo_case",
                "10 秒体验长春示范库",
                params={"project_id": "changchun_default"},
            ),
        ]
    if milestone_id == "M1_REDLINE_VERIFIED":
        actions = [
            make_ui_action(
                "open_redline_drawer",
                "在地图上绘制红线",
                primary=True,
                description="切换 2D 俯视并在地图上点选多边形角点保存研究红线",
                params={"draw_mode": "boundary"},
            ),
            make_ui_action(
                "import_layer",
                "导入红线文件 (SHP/DXF/KML/GeoJSON)",
                params={"layer": "boundary"},
            ),
            make_ui_action(
                "send_agent_prompt",
                "按地名定位并引导画红线",
                params={"prompt": f"请帮我按地名定位基地（{project_name or '请输入城市或地名'}），并带我在地图上划定研究红线"},
            ),
            make_ui_action(
                "load_demo_case",
                "体验长春示范案例",
                params={"project_id": "changchun_default"},
            ),
        ]
        if redline_status == "preset_seed":
            actions.insert(
                0,
                make_ui_action(
                    "send_agent_prompt",
                    "确认当前预设红线为正式研究范围",
                    primary=True,
                    params={"prompt": "请帮我确认当前预设红线（confirm_preset_redline），升级为正式核验的研究红线。"},
                ),
            )
            actions[1]["primary"] = False
        return actions
    if milestone_id == "M2_BASE_GIS":
        return [
            make_ui_action(
                "fetch_base_data",
                "一键获取 OSM 路网与 3D 建筑",
                primary=True,
                description="按当前研究红线自动拉取周边 OSM 道路与建筑基底",
                params={"via_agent": True},
            ),
            make_ui_action(
                "import_layer",
                "手动导入路网/建筑/地块图层",
                params={"layer": "roads"},
            ),
            make_ui_action(
                "open_data_guide",
                "查看规划数据获取指南",
                params={"topic": "base_gis"},
            ),
        ]
    if milestone_id == "M3_DIAGNOSIS_LOCKED":
        return [
            make_ui_action(
                "send_agent_prompt",
                "一键运行空间句法与 MPI 诊断",
                primary=True,
                params={"prompt": "请帮我对当前基地运行空间句法分析和 AHP-MPI 综合评价，并推荐优先更新的目标地块。"},
            ),
            make_ui_action(
                "select_target_plot",
                "前往诊断面板锁定目标地块",
                params={"studio": "diagnosis", "tab": "targeting"},
            ),
            make_ui_action(
                "open_plot_drawer",
                "在地图上绘制更新地块",
                params={"draw_mode": "plot"},
            ),
        ]
    if milestone_id == "M4_STRATEGY_MASSING":
        return [
            make_ui_action(
                "send_agent_prompt",
                "推演强排体块与更新策略",
                primary=True,
                params={"prompt": "请基于当前锁定地块与现状诊断，加载强排体块工具包并评估建筑高度、容积率与密度指标。"},
            ),
            make_ui_action(
                "navigate",
                "前往策略与总体设计",
                params={"studio": "strategy"},
            ),
        ]
    if milestone_id == "M5_STATUTORY_COMPLIANCE":
        return [
            make_ui_action(
                "send_agent_prompt",
                "运行日照、消防与三区三线合规校核",
                primary=True,
                params={"prompt": "请加载法定合规工具包，对当前方案开展日照间距、消防通道与三区三线校核。"},
            ),
            make_ui_action(
                "navigate",
                "查看规划导则与法规",
                params={"studio": "masterplan"},
            ),
        ]
    return [
        make_ui_action(
            "navigate",
            "进入空间 AIGC 工坊出图",
            primary=True,
            params={"studio": "aigc"},
        ),
        make_ui_action(
            "navigate",
            "前往成果交付与导出",
            params={"studio": "delivery"},
        ),
    ]


def _can_auto_resolve_tools_for(milestone_id: str) -> list[str]:
    mapping = {
        "M0_PROJECT": ["list_projects", "create_project_workspace", "switch_project"],
        "M1_REDLINE_VERIFIED": ["geocode_place_and_propose_redline", "confirm_preset_redline"],
        "M2_BASE_GIS": ["auto_hydrate_site_context", "fetch_osm_reference_for_redline"],
        "M3_DIAGNOSIS_LOCKED": ["run_spatial_syntax_analysis", "compute_ahp_mpi_ranking", "lock_target_plot"],
        "M4_STRATEGY_MASSING": ["evaluate_s4_massing", "optimize_s4_massing_params"],
        "M5_STATUTORY_COMPLIANCE": ["check_sunlight_and_fire", "check_three_lines_compliance", "query_statutory_rag"],
        "M6_AIGC_DELIVERY": ["generate_nano_banana_image"],
    }
    return list(mapping.get(milestone_id, ()))


def compute_project_readiness(
    project_id: str | None = None,
    engine: Any = None,
    *,
    project_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Compute the canonical 0->1 project readiness state, milestone list, counts, and blockers."""
    pid, proj_name, city, resolved_dir, eng = _resolve_project_meta_and_dir(
        project_id,
        engine=engine,
        project_dir=project_dir,
    )
    facts = _read_workspace_facts_ro(pid, eng, resolved_dir)
    mat_total, mat_conn, mat_disc = _read_materials_counts_ro(pid, resolved_dir)
    harness_act = _read_harness_activity_ro(pid, resolved_dir)

    redline_status = _determine_redline_status(pid, facts)
    roads_count = max(int(facts["roads"]), int(facts["road_syntax_v2"]), int(facts["fused_mvt_roads"]))
    counts = {
        "plots": int(facts["plots"]),
        "buildings": int(facts["buildings"]),
        "roads": roads_count,
        "poi": int(facts["poi"]),
        "materials": int(mat_total),
    }

    completed_stages: set[str] = set(facts["completed_stages"])
    has_roads = roads_count > 0 or bool(facts["osm_context_mounted"])
    has_urban_fabric = int(facts["buildings"]) > 0 or int(facts["plots"]) > 0
    has_syntax = int(facts["road_syntax_v2"]) > 0 or bool(facts["has_syntax_bus"])
    has_mpi = bool(facts["has_mpi_bus"])
    locked_plot = facts["locked_target_plot"]

    m0_ready = bool(pid)
    m1_ready = m0_ready and redline_status in ("verified_explicit", "preset_seed", "demo")
    m2_ready = m1_ready and has_roads and has_urban_fabric
    m3_ready = m2_ready and (has_syntax or has_mpi) and (locked_plot is not None)
    m4_ready = m3_ready and (
        bool(completed_stages & {"06", "07", "08"})
        or int(facts["plot_massing_schemes"]) > 0
        or harness_act["has_massing_study"]
    )
    m5_ready = m4_ready and (
        bool(completed_stages & {"09", "10", "12"})
        or harness_act["has_statutory_check"]
    )
    m6_ready = m5_ready and (
        bool(completed_stages & {"11", "13", "15"})
        or harness_act["has_delivery_artifact"]
    )

    ready_flags: dict[str, bool] = {
        "M0_PROJECT": m0_ready,
        "M1_REDLINE_VERIFIED": m1_ready,
        "M2_BASE_GIS": m2_ready,
        "M3_DIAGNOSIS_LOCKED": m3_ready,
        "M4_STRATEGY_MASSING": m4_ready,
        "M5_STATUTORY_COMPLIANCE": m5_ready,
        "M6_AIGC_DELIVERY": m6_ready,
    }

    # Determine `current_milestone` (first incomplete milestone, or M6 if all done)
    current_milestone = "M6_AIGC_DELIVERY"
    for mid in MILESTONE_ORDER:
        if not ready_flags[mid]:
            current_milestone = mid
            break

    redline_detail_map = {
        "missing": "尚未划定研究红线，请先在地图上手绘或导入红线文件。",
        "demo": "当前为长春教学示范红线，可直接体验全流程或新建自有工程。",
        "preset_seed": "已载入教学预设红线（可直接使用，亦建议确认升级或手绘精确红线）。",
        "verified_explicit": "已绑定并核验本项目研究红线。",
    }
    diag_parts = [
        "句法已算" if has_syntax else "句法待算",
        "MPI已评" if has_mpi else "MPI待评",
        f"已锁地块({locked_plot['name']})" if locked_plot else "未锁目标地块",
    ]
    details_map: dict[str, str] = {
        "M0_PROJECT": f"当前工程：{proj_name}" + (f"（{city}）" if city else ""),
        "M1_REDLINE_VERIFIED": redline_detail_map.get(redline_status, ""),
        "M2_BASE_GIS": (
            f"已就绪：路网 {counts['roads']} 条、建筑 {counts['buildings']} 栋、地块 {counts['plots']} 块、POI {counts['poi']} 个"
            if m2_ready
            else f"现状底图不完整（路网 {counts['roads']} / 建筑 {counts['buildings']} / 地块 {counts['plots']}），可一键获取 OSM 与 3D 建筑。"
        ),
        "M3_DIAGNOSIS_LOCKED": " · ".join(diag_parts),
        "M4_STRATEGY_MASSING": "已完成策略定位或强排体块评估" if m4_ready else "尚未完成设计策略或强排体块推演。",
        "M5_STATUTORY_COMPLIANCE": "已完成日照/消防/三区三线校核或导则编制" if m5_ready else "尚未执行法定红线、日照与消防合规校核。",
        "M6_AIGC_DELIVERY": "已产出空间 AIGC 渲染或交付成果" if m6_ready else "可进入空间 AIGC 工坊出图或导出规划成果图册。",
    }

    milestones: list[dict[str, Any]] = []
    seen_current = False
    for mid in MILESTONE_ORDER:
        if ready_flags[mid]:
            m_status = "ready"
        elif not seen_current:
            m_status = "current"
            seen_current = True
        else:
            m_status = "locked"
        milestones.append({
            "id": mid,
            "title": MILESTONE_TITLES[mid],
            "status": m_status,
            "detail": details_map[mid],
            "actions": _actions_for_milestone(
                mid,
                redline_status=redline_status,
                project_name=proj_name,
            ),
        })

    blockers: list[dict[str, Any]] = []
    if redline_status == "missing":
        blockers.append(
            make_interactive_card(
                title="尚未划定研究红线",
                summary="开展底图拉取、空间句法、定量诊断与体块推演前，请先在地图上绘制研究红线、导入红线文件，或输入地名让 AI 带你定位。",
                actions=_actions_for_milestone("M1_REDLINE_VERIFIED", redline_status="missing", project_name=proj_name),
                card_type="prerequisite_blocker",
                severity="warning",
                missing_milestone="M1_REDLINE_VERIFIED",
                card_id=f"blocker_{pid}_m1",
            )
        )
    elif redline_status == "preset_seed":
        blockers.append(
            make_interactive_card(
                title="当前为教学预设红线",
                summary="可以直接预览与分析，若需作为正式项目范围使用，建议一键确认预设红线或在地图上重绘精确边界。",
                actions=_actions_for_milestone("M1_REDLINE_VERIFIED", redline_status="preset_seed", project_name=proj_name),
                card_type="preset_redline_notice",
                severity="info",
                missing_milestone=None,
                card_id=f"notice_{pid}_preset_redline",
            )
        )

    if m1_ready and not m2_ready:
        blockers.append(
            make_interactive_card(
                title="缺少基础 GIS 底图（路网 / 建筑 / 地块）",
                summary=f"当前仅有路网 {counts['roads']} 条、建筑 {counts['buildings']} 栋、地块 {counts['plots']} 块。建议按红线一键获取 OSM 路网与 3D 建筑，或导入本地矢量图层。",
                actions=_actions_for_milestone("M2_BASE_GIS", redline_status=redline_status, project_name=proj_name),
                card_type="prerequisite_blocker",
                severity="warning",
                missing_milestone="M2_BASE_GIS",
                card_id=f"blocker_{pid}_m2",
            )
        )
    elif m2_ready and not m3_ready:
        blockers.append(
            make_interactive_card(
                title="尚未完成现状诊断或锁定目标地块",
                summary=f"当前进度：{' · '.join(diag_parts)}。完成空间句法 / MPI 评价并锁定目标地块后，即可进入策略与强排体块推演。",
                actions=_actions_for_milestone("M3_DIAGNOSIS_LOCKED", redline_status=redline_status, project_name=proj_name),
                card_type="prerequisite_blocker",
                severity="info",
                missing_milestone="M3_DIAGNOSIS_LOCKED",
                card_id=f"blocker_{pid}_m3",
            )
        )

    return {
        "project_id": pid,
        "project_name": proj_name,
        "city": city,
        "redline_status": redline_status,
        "boundary_revision": facts["boundary_revision"],
        "current_milestone": current_milestone,
        "milestones": milestones,
        "counts": counts,
        "materials_connected": mat_conn,
        "materials_disconnected": mat_disc,
        "locked_target_plot": locked_plot,
        "completed_stages": sorted(completed_stages),
        "blockers": blockers,
    }


def check_milestones(
    required: Sequence[str],
    readiness: dict[str, Any],
) -> dict[str, Any]:
    """Verify whether all required milestones are `ready` in a computed readiness payload.

    When unmet, returns structured remediation metadata (`missing_milestone`,
    `can_auto_resolve_tools`, `ui_actions`, `interactive_card`) instead of a raw dead-end string.
    """
    req_list = [str(m).strip() for m in (required or ()) if str(m).strip()]
    if not req_list:
        return {"ok": True, "missing_milestones": []}

    by_id = {
        str(m.get("id")): m
        for m in (readiness.get("milestones") or [])
        if isinstance(m, dict) and m.get("id")
    }
    missing = [mid for mid in req_list if (by_id.get(mid) or {}).get("status") != "ready"]
    if not missing:
        return {"ok": True, "missing_milestones": []}

    first_missing = missing[0]
    m_obj = by_id.get(first_missing) or {}
    m_title = str(m_obj.get("title") or MILESTONE_TITLES.get(first_missing, first_missing))
    m_detail = str(m_obj.get("detail") or f"前置步骤「{m_title}」尚未完成。")
    redline_status = str(readiness.get("redline_status") or "missing")
    proj_name = str(readiness.get("project_name") or readiness.get("project_id") or "")
    actions = list(m_obj.get("actions") or _actions_for_milestone(
        first_missing,
        redline_status=redline_status,
        project_name=proj_name,
    ))
    card = make_interactive_card(
        title=f"需先完成前置步骤：{m_title}",
        summary=m_detail,
        actions=actions,
        card_type="prerequisite_blocker",
        severity="warning",
        missing_milestone=first_missing,
    )
    return {
        "ok": False,
        "reason_code": "PREREQUISITE_UNMET",
        "missing_milestone": first_missing,
        "missing_milestones": missing,
        "message": f"前置里程碑 {first_missing}（{m_title}）尚未就绪：{m_detail}",
        "can_auto_resolve_tools": _can_auto_resolve_tools_for(first_missing),
        "ui_actions": actions,
        "interactive_card": card,
    }


def build_workspace_state_snapshot(
    project_id: str | None,
    engine: Any = None,
    ui_context: dict[str, Any] | None = None,
    *,
    project_dir: Path | str | None = None,
    readiness: dict[str, Any] | None = None,
) -> str:
    """Build a concise, live per-turn `<workspace_state_snapshot>` strictly <= 1,200 tokens."""
    state = readiness or compute_project_readiness(
        project_id,
        engine=engine,
        project_dir=project_dir,
    )
    counts = state.get("counts") or {}
    completed_stages = state.get("completed_stages") or []
    locked = state.get("locked_target_plot")
    milestones = state.get("milestones") or []
    blockers = state.get("blockers") or []

    ms_summary = " -> ".join(
        f"{m['id']}:{'✓' if m['status'] == 'ready' else ('●' if m['status'] == 'current' else '○')}"
        for m in milestones
    )

    lines: list[str] = [
        "<workspace_state_snapshot>",
        f"工程: {state.get('project_name')} (id={state.get('project_id')}, city={state.get('city') or '未指定'})",
        f"当前里程碑: {state.get('current_milestone')} | 红线状态: {state.get('redline_status')}",
        f"0->1 进度: {ms_summary}",
        (
            f"空间要素: plots={counts.get('plots', 0)}, buildings={counts.get('buildings', 0)}, "
            f"roads={counts.get('roads', 0)}, poi={counts.get('poi', 0)}, "
            f"materials={counts.get('materials', 0)} (connected={state.get('materials_connected', 0)}, "
            f"disconnected={state.get('materials_disconnected', 0)})"
        ),
        f"已完成阶段(17阶段): {', '.join(completed_stages) if completed_stages else '无'}",
        f"已锁定目标地块: {locked['name']} (plot_id={locked['plot_id']})" if isinstance(locked, dict) else "已锁定目标地块: 无",
    ]

    if isinstance(ui_context, dict) and ui_context:
        ctx_parts = [
            f"{k}={v}"
            for k, v in (
                ("active_view", ui_context.get("active_view")),
                ("active_tab", ui_context.get("active_tab")),
                ("active_stage", ui_context.get("active_stage")),
                ("selected_plot_id", ui_context.get("selected_plot_id")),
                ("active_draw_mode", ui_context.get("active_draw_mode")),
                ("map_zoom", ui_context.get("map_zoom")),
            )
            if v is not None and str(v).strip() != ""
        ]
        if ctx_parts:
            lines.append("当前界面上下文: " + ", ".join(ctx_parts))

    if blockers:
        lines.append("当前阻塞/提醒:")
        for b in blockers[:3]:
            act_labels = ", ".join(
                f"{a.get('label')}[{a.get('kind')}]"
                for a in (b.get("actions") or [])[:4]
                if isinstance(a, dict)
            )
            lines.append(
                f"- [{b.get('missing_milestone') or b.get('card_type')}] {b.get('title')}: "
                f"{b.get('summary')} | 可用前端动作: {act_labels}"
            )
    else:
        lines.append("当前阻塞/提醒: 无核心前置阻塞")

    lines.append(
        "执行指令: 请使用清晰易懂的中文规划术语与 Markdown 排版回复，严禁向用户倾倒原始 JSON。"
        "若缺少前置条件（如未划定红线或缺少底图），请立即调用 propose_ui_action 发送可点击按钮（如 open_redline_drawer / import_layer / fetch_base_data / open_data_guide / load_demo_case），不要只回复“无法执行”。"
    )
    lines.append("</workspace_state_snapshot>")

    text = "\n".join(lines)
    if len(text) > MAX_SNAPSHOT_CHARS:
        suffix = "\n</workspace_state_snapshot>"
        text = text[: MAX_SNAPSHOT_CHARS - len(suffix) - 3] + "..." + suffix
    return text
