"""Durable Multi-Skill Agent Orchestrator with DuckDB checkpoints, pause/resume, and evidence staleness checks.

All durable tables (`orchestrator_runs`, `orchestrator_steps`) live exclusively inside
`<project_dir>/harness-proposals.duckdb` using `_DB_LOCK` and `_DB_CONFIG`.
This module NEVER mutates `workspace.duckdb`.
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import importlib
import inspect
import json
from pathlib import Path
from time import perf_counter
from typing import Any
from uuid import uuid4

import duckdb

from desktop.backend.harness_core.observability import UsageLedgerStore, _init_observability_tables
from desktop.backend.harness_r0.contracts import ContractError, digest
from desktop.backend.harness_sp1.store import (
    StoreError,
    _DB_CONFIG,
    _DB_LOCK,
    _check_ref,
    _db_path,
    _encode,
    _init_tables,
)

ORCHESTRATOR_REV = "l4-orchestrator.v1"

SUPPORTED_STEP_SKILLS: tuple[str, ...] = (
    "s2_diagnosis",
    "s4_massing",
    "sunlight_fire",
    "three_lines",
    "district_fabric",
    "rural_village",
    "sp2_rules",
    "s5_negotiation",
    "s6_narrative",
)

STEP_METADATA: dict[str, dict[str, str]] = {
    "s2_diagnosis": {"title": "S2 现状定量诊断（句法 / 绿视率 / MPI）", "category": "diagnosis"},
    "s4_massing": {"title": "S4 参数化体块推敲与控规自修复", "category": "massing"},
    "sunlight_fire": {"title": "GB 50180 日照几何与 GB 50016 消防间距校核", "category": "statutory_solver"},
    "three_lines": {"title": "三区三线与国土空间用地兼容校验", "category": "statutory_solver"},
    "district_fabric": {"title": "多地块片区肌理、视廊与容量平衡", "category": "statutory_solver"},
    "rural_village": {"title": "多规合一实用性村庄规划合规校核", "category": "statutory_solver"},
    "sp2_rules": {"title": "YAML 规范规则与 RAG 条文溯源校核", "category": "rules"},
    "s5_negotiation": {"title": "S5 多方利益相关者双向协商矩阵", "category": "negotiation"},
    "s6_narrative": {"title": "S6 校核器 5 零矛盾说明书草稿生成", "category": "delivery"},
}

PIPELINES: dict[str, dict[str, Any]] = {
    "urban_renewal_full": {
        "pipeline_id": "urban_renewal_full",
        "title": "城市更新全流程多智能体编排",
        "description": "串联现状定量诊断、参数化体块推敲、日照消防校验、规范条文校核、多方协商与说明书草稿。",
        "steps": ["s2_diagnosis", "s4_massing", "sunlight_fire", "sp2_rules", "s5_negotiation", "s6_narrative"],
    },
    "parcel_massing_compliance": {
        "pipeline_id": "parcel_massing_compliance",
        "title": "地块体块与法定规范联合校验",
        "description": "面向重点更新地块，依次执行体块生成、日照消防、三区三线、多地块肌理容量与规则条文校核。",
        "steps": ["s4_massing", "sunlight_fire", "three_lines", "district_fabric", "sp2_rules"],
    },
    "rural_village_plan": {
        "pipeline_id": "rural_village_plan",
        "title": "多规合一实用性村庄规划编排",
        "description": "面向乡村与村庄规划，串联三区三线底线核查、村庄分类/宅基地/耕地占补校核、规范校核与说明书草稿。",
        "steps": ["three_lines", "rural_village", "sp2_rules", "s6_narrative"],
    },
}

_TERMINAL_RUN_STATUSES = frozenset({"completed", "cancelled"})
_COMPLETED_STEP_STATUSES = frozenset({"ok", "blocked", "insufficient_data", "skipped"})
_PLANNING_SOLVER_MODULES: dict[str, str] = {
    "sunlight_fire": "desktop.backend.harness_planning.sunlight_fire",
    "three_lines": "desktop.backend.harness_planning.three_lines",
    "district_fabric": "desktop.backend.harness_planning.district_fabric",
    "rural_village": "desktop.backend.harness_planning.rural_village",
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _solver_installed(skill_id: str) -> bool:
    mod_name = _PLANNING_SOLVER_MODULES.get(skill_id)
    if not mod_name:
        return True
    try:
        importlib.import_module(mod_name)
        return True
    except ModuleNotFoundError:
        return False
    except Exception:
        return False


def list_pipelines() -> dict[str, Any]:
    """Return built-in pipelines and step skill catalog with live solver availability."""
    skill_catalog = [
        {
            "skill_id": sid,
            "title": STEP_METADATA[sid]["title"],
            "category": STEP_METADATA[sid]["category"],
            "installed": _solver_installed(sid),
        }
        for sid in SUPPORTED_STEP_SKILLS
    ]
    return {
        "operator_rev": ORCHESTRATOR_REV,
        "pipelines": [
            {
                **p,
                "step_details": [
                    {
                        "skill_id": s,
                        "title": STEP_METADATA[s]["title"],
                        "installed": _solver_installed(s),
                    }
                    for s in p["steps"]
                ],
            }
            for p in PIPELINES.values()
        ],
        "supported_steps": skill_catalog,
    }


def _init_orchestrator_tables(db: duckdb.DuckDBPyConnection) -> None:
    _init_tables(db)
    _init_observability_tables(db)
    db.execute("""
        CREATE TABLE IF NOT EXISTS orchestrator_runs (
            project_id VARCHAR NOT NULL,
            run_id VARCHAR NOT NULL,
            trace_id VARCHAR NOT NULL,
            pipeline_id VARCHAR NOT NULL,
            title VARCHAR NOT NULL,
            status VARCHAR NOT NULL,
            provider_mode VARCHAR NOT NULL,
            step_index BIGINT NOT NULL,
            total_steps BIGINT NOT NULL,
            pause_after_step BIGINT,
            boundary_revision VARCHAR,
            project_version BIGINT,
            evidence_revision BIGINT NOT NULL,
            config_json VARCHAR NOT NULL,
            context_json VARCHAR NOT NULL,
            artifact_refs_json VARCHAR NOT NULL,
            error_code VARCHAR,
            error_message VARCHAR,
            created_at VARCHAR NOT NULL,
            updated_at VARCHAR NOT NULL,
            PRIMARY KEY (project_id, run_id)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS orchestrator_steps (
            project_id VARCHAR NOT NULL,
            run_id VARCHAR NOT NULL,
            step_index BIGINT NOT NULL,
            step_id VARCHAR NOT NULL,
            skill_id VARCHAR NOT NULL,
            title VARCHAR NOT NULL,
            status VARCHAR NOT NULL,
            reason_code VARCHAR,
            artifact_ref VARCHAR,
            duration_ms BIGINT,
            output_json VARCHAR NOT NULL,
            created_at VARCHAR NOT NULL,
            updated_at VARCHAR NOT NULL,
            PRIMARY KEY (project_id, run_id, step_index)
        )
    """)


def _read_current_evidence_revision(db: duckdb.DuckDBPyConnection, project_id: str) -> int:
    exists = db.execute(
        """
        SELECT 1 FROM information_schema.tables
        WHERE table_schema = 'main' AND table_name = 'field_evidence_state'
        LIMIT 1
        """
    ).fetchone()
    if not exists:
        return 0
    row = db.execute(
        "SELECT evidence_revision FROM field_evidence_state WHERE project_id = ?",
        [project_id],
    ).fetchone()
    return int(row[0]) if row and row[0] is not None else 0


def _compute_overall_verdict(steps: list[dict[str, Any]], run_status: str) -> str:
    if run_status == "failed":
        return "failed"
    if run_status == "cancelled":
        return "cancelled"
    statuses = [s["status"] for s in steps]
    if "failed" in statuses:
        return "failed"
    if "blocked" in statuses:
        return "blocked"
    if any(st in ("pending", "running") for st in statuses):
        return run_status
    if any(st == "insufficient_data" for st in statuses) and not any(st == "ok" for st in statuses):
        return "insufficient_data"
    if "insufficient_data" in statuses:
        return "insufficient_data"
    if all(st == "skipped" for st in statuses):
        return "skipped"
    return "ok"


def _resolve_workspace_boundary_meta(engine, project_id: str) -> tuple[str | None, int | None]:
    """Pure read-only lookup of current boundary revision & project version (never invokes ensure_project_initialized)."""
    if engine is None:
        return None, None
    try:
        ver = int(engine.get_project_version(project_id))
    except Exception:
        ver = None
    rev: str | None = None
    try:
        conn = engine._get_connection(project_id)
        with closing(conn.cursor()) as db:
            if engine._table_exists(db, "stage_bus"):
                row = db.execute(
                    "SELECT payload_json FROM main.stage_bus WHERE stage_code='00' AND key='layer_source_boundary' LIMIT 1"
                ).fetchone()
                if row and row[0]:
                    meta = json.loads(row[0])
                    if isinstance(meta, dict) and meta.get("revision"):
                        rev = str(meta["revision"])
            if not rev and engine._table_exists(db, "boundary"):
                brow = db.execute(
                    """
                    SELECT md5(string_agg(sig, '' ORDER BY sig))
                    FROM (
                        SELECT md5(ST_AsWKB(geom)) AS sig
                        FROM main.boundary
                        WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom) AND ST_IsValid(geom) AND ST_Dimension(geom)=2
                    )
                    """
                ).fetchone()
                if brow and brow[0]:
                    rev = str(brow[0])
    except Exception:
        rev = None
    return rev, ver


def _call_with_matching_kwargs(fn, candidates: dict[str, Any]) -> Any:
    """Invoke a planning solver function passing only parameters accepted by its signature."""
    sig = inspect.signature(fn)
    params = sig.parameters
    accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    if accepts_var_kw:
        return fn(**{k: v for k, v in candidates.items() if v is not None})
    bound: dict[str, Any] = {}
    for name, p in params.items():
        if name in candidates and candidates[name] is not None:
            bound[name] = candidates[name]
        elif name in candidates and p.default is inspect.Parameter.empty:
            bound[name] = candidates[name]
    return fn(**bound)


def _find_callable(mod, names: tuple[str, ...]):
    for name in names:
        fn = getattr(mod, name, None)
        if callable(fn):
            return fn
    return None


def _extract_buildings_from_massing_fc(fc: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not isinstance(fc, dict):
        return []
    out: list[dict[str, Any]] = []
    for feat in fc.get("features") or []:
        props = feat.get("properties") or {}
        if props.get("op") != "massing":
            continue
        geom = feat.get("geometry")
        if not isinstance(geom, dict):
            continue
        out.append({
            "building_id": str(props.get("feature_ref") or feat.get("id") or f"bldg_{len(out) + 1}"),
            "height_m": float(props.get("height_m") or 12.0),
            "floors": int(props.get("top_floors") or props.get("floors") or 3),
            "is_residential": True,
            "geometry": geom,
        })
    return out


class Orchestrator:
    """Durable multi-skill orchestrator backed by DuckDB checkpoints inside harness-proposals.duckdb."""

    def __init__(self, folder: Path | str, project_id: str, *, engine: Any = None):
        self.folder = Path(folder)
        self.project_id = _check_ref(project_id, "INVALID_PROJECT_ID")
        self.engine = engine
        self.ledger = UsageLedgerStore(self.folder, self.project_id)

    def _hydrate_run(
        self,
        db: duckdb.DuckDBPyConnection,
        run_row: tuple[Any, ...],
        *,
        current_boundary_revision: str | None = None,
        current_project_version: int | None = None,
        include_events: bool = True,
    ) -> dict[str, Any]:
        run_id = str(run_row[0])
        trace_id = str(run_row[1])
        run_status = str(run_row[4])
        run_boundary_rev = run_row[9]
        run_project_ver = int(run_row[10]) if run_row[10] is not None else None
        run_evidence_rev = int(run_row[11] or 0)
        cur_evidence_rev = _read_current_evidence_revision(db, self.project_id)

        stale_reasons: list[str] = []
        if cur_evidence_rev != run_evidence_rev:
            stale_reasons.append("FIELD_EVIDENCE_UPDATED")
        if current_boundary_revision is not None and run_boundary_rev and current_boundary_revision != run_boundary_rev:
            stale_reasons.append("BOUNDARY_UPDATED")
        if current_project_version is not None and run_project_ver is not None and int(current_project_version) != run_project_ver:
            stale_reasons.append("PROJECT_VERSION_UPDATED")

        step_rows = db.execute(
            """
            SELECT step_index, step_id, skill_id, title, status, reason_code,
                   artifact_ref, duration_ms, output_json, created_at, updated_at
            FROM orchestrator_steps
            WHERE project_id = ? AND run_id = ?
            ORDER BY step_index ASC
            """,
            [self.project_id, run_id],
        ).fetchall()
        steps = [
            {
                "step_index": int(s[0]),
                "step_id": s[1],
                "skill_id": s[2],
                "title": s[3],
                "status": s[4],
                "reason_code": s[5],
                "artifact_ref": s[6],
                "duration_ms": int(s[7]) if s[7] is not None else None,
                "output": json.loads(s[8]),
                "created_at": s[9],
                "updated_at": s[10],
            }
            for s in step_rows
        ]
        trace_events: list[dict[str, Any]] = []
        if include_events:
            ev_rows = db.execute(
                """
                SELECT event_id, trace_id, run_id, step_id, event_type, level,
                       duration_ms, payload_json, created_at
                FROM orchestrator_events
                WHERE project_id = ? AND run_id = ?
                ORDER BY created_at ASC, event_id ASC
                """,
                [self.project_id, run_id],
            ).fetchall()
            trace_events = [
                {
                    "event_id": e[0],
                    "trace_id": e[1],
                    "run_id": e[2],
                    "step_id": e[3],
                    "event_type": e[4],
                    "level": e[5],
                    "duration_ms": int(e[6]) if e[6] is not None else None,
                    "payload": json.loads(e[7]),
                    "created_at": e[8],
                }
                for e in ev_rows
            ]

        return {
            "project_id": self.project_id,
            "run_id": run_id,
            "trace_id": trace_id,
            "pipeline_id": run_row[2],
            "title": run_row[3],
            "status": run_status,
            "overall_verdict": _compute_overall_verdict(steps, run_status),
            "provider_mode": run_row[5],
            "step_index": int(run_row[6] or 0),
            "total_steps": int(run_row[7] or len(steps)),
            "pause_after_step": int(run_row[8]) if run_row[8] is not None else None,
            "boundary_revision": run_boundary_rev,
            "project_version": run_project_ver,
            "evidence_revision": run_evidence_rev,
            "current_evidence_revision": cur_evidence_rev,
            "stale": len(stale_reasons) > 0,
            "stale_reasons": stale_reasons,
            "config": json.loads(run_row[12]),
            "artifact_refs": json.loads(run_row[14]),
            "error_code": run_row[15],
            "error_message": run_row[16],
            "created_at": run_row[17],
            "updated_at": run_row[18],
            "steps": steps,
            "trace_events": trace_events,
            "operator_rev": ORCHESTRATOR_REV,
        }

    def get_run(
        self,
        run_id: str,
        *,
        current_boundary_revision: str | None = None,
        current_project_version: int | None = None,
    ) -> dict[str, Any]:
        rid = _check_ref(run_id, "INVALID_RUN_ID")
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                raise StoreError("ORCHESTRATOR_RUN_NOT_FOUND", 404)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_orchestrator_tables(db)
                row = db.execute(
                    """
                    SELECT run_id, trace_id, pipeline_id, title, status, provider_mode,
                           step_index, total_steps, pause_after_step, boundary_revision,
                           project_version, evidence_revision, config_json, context_json,
                           artifact_refs_json, error_code, error_message, created_at, updated_at
                    FROM orchestrator_runs
                    WHERE project_id = ? AND run_id = ?
                    """,
                    [self.project_id, rid],
                ).fetchone()
                if row is None:
                    raise StoreError("ORCHESTRATOR_RUN_NOT_FOUND", 404)
                return self._hydrate_run(
                    db,
                    row,
                    current_boundary_revision=current_boundary_revision,
                    current_project_version=current_project_version,
                    include_events=True,
                )

    def list_runs(
        self,
        *,
        limit: int = 20,
        current_boundary_revision: str | None = None,
        current_project_version: int | None = None,
    ) -> list[dict[str, Any]]:
        cap = max(1, min(100, int(limit)))
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return []
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_orchestrator_tables(db)
                rows = db.execute(
                    """
                    SELECT run_id, trace_id, pipeline_id, title, status, provider_mode,
                           step_index, total_steps, pause_after_step, boundary_revision,
                           project_version, evidence_revision, config_json, context_json,
                           artifact_refs_json, error_code, error_message, created_at, updated_at
                    FROM orchestrator_runs
                    WHERE project_id = ?
                    ORDER BY created_at DESC, run_id DESC
                    LIMIT ?
                    """,
                    [self.project_id, cap],
                ).fetchall()
                return [
                    self._hydrate_run(
                        db,
                        row,
                        current_boundary_revision=current_boundary_revision,
                        current_project_version=current_project_version,
                        include_events=False,
                    )
                    for row in rows
                ]

    def start_run(
        self,
        *,
        pipeline_id: str = "urban_renewal_full",
        steps: list[str] | None = None,
        title: str | None = None,
        provider_mode: str = "auto",
        pause_after_step: int | None = None,
        allow_remote_summary: bool = False,
        public_data_confirmed: bool = False,
        config: dict[str, Any] | None = None,
        boundary_revision: str | None = None,
        project_version: int | None = None,
        defer_execution: bool = False,
    ) -> dict[str, Any]:
        """Create a durable multi-stage run in DuckDB and execute up to optional `pause_after_step` checkpoint."""
        pid_key = str(pipeline_id or "urban_renewal_full").strip()
        if pid_key == "custom":
            if not isinstance(steps, list) or not steps:
                raise StoreError("CUSTOM_STEPS_REQUIRED", 422)
            step_skills = [str(s).strip() for s in steps]
            invalid = [s for s in step_skills if s not in SUPPORTED_STEP_SKILLS]
            if invalid:
                raise StoreError("UNSUPPORTED_STEP_SKILL", 422)
            run_title = str(title or "自定义多技能编排").strip()[:120]
        elif pid_key in PIPELINES:
            spec = PIPELINES[pid_key]
            step_skills = list(spec["steps"])
            run_title = str(title or spec["title"]).strip()[:120]
        else:
            raise StoreError("UNKNOWN_PIPELINE_ID", 422)

        if provider_mode not in ("auto", "deepseek", "urbandraw_relay", "ollama_local"):
            raise StoreError("INVALID_PROVIDER_MODE", 422)

        if pause_after_step is not None:
            if isinstance(pause_after_step, bool) or not isinstance(pause_after_step, int) or pause_after_step < 0:
                raise StoreError("INVALID_PAUSE_AFTER_STEP", 422)

        auto_rev, auto_ver = _resolve_workspace_boundary_meta(self.engine, self.project_id)
        eff_rev = boundary_revision or auto_rev
        eff_ver = project_version if project_version is not None else auto_ver

        run_id = f"orch_{uuid4().hex[:12]}"
        trace_id = f"tr_{uuid4().hex[:12]}"
        now = _now_iso()
        merged_cfg = {
            **(config if isinstance(config, dict) else {}),
            "allow_remote_summary": bool(allow_remote_summary),
            "public_data_confirmed": bool(public_data_confirmed),
        }

        with _DB_LOCK:
            self.folder.mkdir(parents=True, exist_ok=True)
            with closing(duckdb.connect(str(_db_path(self.folder)), config=_DB_CONFIG)) as db:
                _init_orchestrator_tables(db)
                ev_rev = _read_current_evidence_revision(db, self.project_id)
                db.execute("BEGIN TRANSACTION")
                try:
                    db.execute(
                        """
                        INSERT INTO orchestrator_runs(
                            project_id, run_id, trace_id, pipeline_id, title, status, provider_mode,
                            step_index, total_steps, pause_after_step, boundary_revision,
                            project_version, evidence_revision, config_json, context_json,
                            artifact_refs_json, error_code, error_message, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            self.project_id,
                            run_id,
                            trace_id,
                            pid_key,
                            run_title,
                            "paused" if (defer_execution or pause_after_step == 0) else "pending",
                            provider_mode,
                            0,
                            len(step_skills),
                            pause_after_step,
                            eff_rev,
                            eff_ver,
                            ev_rev,
                            _encode(merged_cfg),
                            _encode({}),
                            _encode({}),
                            None,
                            None,
                            now,
                            now,
                        ],
                    )
                    for idx, skill in enumerate(step_skills):
                        step_id = f"st_{idx + 1:02d}_{skill}"
                        db.execute(
                            """
                            INSERT INTO orchestrator_steps(
                                project_id, run_id, step_index, step_id, skill_id, title,
                                status, reason_code, artifact_ref, duration_ms, output_json,
                                created_at, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            [
                                self.project_id,
                                run_id,
                                idx,
                                step_id,
                                skill,
                                STEP_METADATA[skill]["title"],
                                "pending",
                                None,
                                None,
                                None,
                                _encode({}),
                                now,
                                now,
                            ],
                        )
                    db.execute("COMMIT")
                except Exception:
                    db.execute("ROLLBACK")
                    raise

        self.ledger.record_event(
            trace_id=trace_id,
            run_id=run_id,
            event_type="run_created",
            payload={
                "pipeline_id": pid_key,
                "total_steps": len(step_skills),
                "provider_mode": provider_mode,
                "pause_after_step": pause_after_step,
                "evidence_revision": ev_rev,
            },
        )
        if defer_execution or pause_after_step == 0:
            self.ledger.record_event(
                trace_id=trace_id,
                run_id=run_id,
                event_type="run_paused",
                payload={"step_index": 0, "reason": "PAUSE_AFTER_STEP_0" if pause_after_step == 0 else "DEFERRED"},
            )
            return self.get_run(run_id, current_boundary_revision=eff_rev, current_project_version=eff_ver)

        return self._execute_from_checkpoint(run_id, pause_after_step=pause_after_step)

    def resume_run(
        self,
        run_id: str,
        *,
        pause_after_step: int | None = None,
        provider_mode: str | None = None,
        allow_remote_summary: bool | None = None,
        public_data_confirmed: bool | None = None,
    ) -> dict[str, Any]:
        """Resume a paused or interrupted durable run from its exact DuckDB checkpoint."""
        rid = _check_ref(run_id, "INVALID_RUN_ID")
        if provider_mode is not None and provider_mode not in ("auto", "deepseek", "urbandraw_relay", "ollama_local"):
            raise StoreError("INVALID_PROVIDER_MODE", 422)
        if pause_after_step is not None and (isinstance(pause_after_step, bool) or not isinstance(pause_after_step, int) or pause_after_step < 0):
            raise StoreError("INVALID_PAUSE_AFTER_STEP", 422)

        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                raise StoreError("ORCHESTRATOR_RUN_NOT_FOUND", 404)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_orchestrator_tables(db)
                row = db.execute(
                    "SELECT trace_id, status, step_index, provider_mode, config_json FROM orchestrator_runs WHERE project_id = ? AND run_id = ?",
                    [self.project_id, rid],
                ).fetchone()
                if row is None:
                    raise StoreError("ORCHESTRATOR_RUN_NOT_FOUND", 404)
                trace_id, status, cur_idx, cur_provider, cfg_raw = row[0], row[1], int(row[2]), row[3], row[4]
                if status in _TERMINAL_RUN_STATUSES:
                    raise StoreError("RUN_ALREADY_TERMINAL", 409)
                cfg = json.loads(cfg_raw)
                if allow_remote_summary is not None:
                    cfg["allow_remote_summary"] = bool(allow_remote_summary)
                if public_data_confirmed is not None:
                    cfg["public_data_confirmed"] = bool(public_data_confirmed)
                next_provider = provider_mode or cur_provider
                db.execute(
                    """
                    UPDATE orchestrator_runs
                    SET provider_mode = ?, pause_after_step = ?, config_json = ?, updated_at = ?
                    WHERE project_id = ? AND run_id = ?
                    """,
                    [next_provider, pause_after_step, _encode(cfg), _now_iso(), self.project_id, rid],
                )

        self.ledger.record_event(
            trace_id=trace_id,
            run_id=rid,
            event_type="run_resumed",
            payload={"from_step_index": cur_idx, "pause_after_step": pause_after_step},
        )
        return self._execute_from_checkpoint(rid, pause_after_step=pause_after_step)

    def cancel_run(self, run_id: str) -> dict[str, Any]:
        """Cancel a non-terminal run and mark all pending steps cancelled."""
        rid = _check_ref(run_id, "INVALID_RUN_ID")
        now = _now_iso()
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                raise StoreError("ORCHESTRATOR_RUN_NOT_FOUND", 404)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_orchestrator_tables(db)
                row = db.execute(
                    "SELECT trace_id, status, step_index FROM orchestrator_runs WHERE project_id = ? AND run_id = ?",
                    [self.project_id, rid],
                ).fetchone()
                if row is None:
                    raise StoreError("ORCHESTRATOR_RUN_NOT_FOUND", 404)
                trace_id, status, cur_idx = row[0], row[1], int(row[2])
                if status == "completed":
                    raise StoreError("RUN_ALREADY_COMPLETED", 409)
                db.execute("BEGIN TRANSACTION")
                try:
                    db.execute(
                        "UPDATE orchestrator_runs SET status = 'cancelled', updated_at = ? WHERE project_id = ? AND run_id = ?",
                        [now, self.project_id, rid],
                    )
                    db.execute(
                        """
                        UPDATE orchestrator_steps
                        SET status = 'cancelled', reason_code = 'RUN_CANCELLED', updated_at = ?
                        WHERE project_id = ? AND run_id = ? AND status IN ('pending', 'running')
                        """,
                        [now, self.project_id, rid],
                    )
                    db.execute("COMMIT")
                except Exception:
                    db.execute("ROLLBACK")
                    raise

        self.ledger.record_event(
            trace_id=trace_id,
            run_id=rid,
            event_type="run_cancelled",
            payload={"step_index": cur_idx},
        )
        return self.get_run(rid)

    def _execute_from_checkpoint(self, run_id: str, *, pause_after_step: int | None) -> dict[str, Any]:
        # Load current checkpoint fresh from DuckDB
        with _DB_LOCK:
            with closing(duckdb.connect(str(_db_path(self.folder)), config=_DB_CONFIG)) as db:
                _init_orchestrator_tables(db)
                row = db.execute(
                    """
                    SELECT trace_id, status, provider_mode, step_index, total_steps,
                           boundary_revision, project_version, config_json, context_json, artifact_refs_json,
                           pipeline_id
                    FROM orchestrator_runs
                    WHERE project_id = ? AND run_id = ?
                    """,
                    [self.project_id, run_id],
                ).fetchone()
                if row is None:
                    raise StoreError("ORCHESTRATOR_RUN_NOT_FOUND", 404)
                trace_id = str(row[0])
                status = str(row[1])
                provider_mode = str(row[2])
                start_idx = int(row[3] or 0)
                total_steps = int(row[4] or 0)
                boundary_rev = row[5]
                project_ver = int(row[6]) if row[6] is not None else None
                config = json.loads(row[7])
                context = json.loads(row[8])
                artifact_refs = json.loads(row[9])
                pipeline_id = str(row[10] or "")
                context.setdefault("pipeline_id", pipeline_id)
                if status in _TERMINAL_RUN_STATUSES:
                    raise StoreError("RUN_ALREADY_TERMINAL", 409)
                db.execute(
                    "UPDATE orchestrator_runs SET status = 'running', updated_at = ? WHERE project_id = ? AND run_id = ?",
                    [_now_iso(), self.project_id, run_id],
                )
                step_rows = db.execute(
                    """
                    SELECT step_index, step_id, skill_id, status
                    FROM orchestrator_steps
                    WHERE project_id = ? AND run_id = ?
                    ORDER BY step_index ASC
                    """,
                    [self.project_id, run_id],
                ).fetchall()

        current_idx = start_idx
        for idx, step_id, skill_id, step_status in step_rows:
            step_idx = int(idx)
            # Zero duplicate execution of already-completed steps across pause/resume/restart!
            if step_idx < current_idx or step_status in _COMPLETED_STEP_STATUSES:
                if step_idx >= current_idx:
                    current_idx = step_idx + 1
                continue

            # Check whether pause checkpoint was already reached before running this step
            if pause_after_step is not None and current_idx >= pause_after_step:
                self._mark_paused(run_id, trace_id, current_idx)
                return self.get_run(run_id)

            # Check if run was cancelled asynchronously
            with _DB_LOCK:
                with closing(duckdb.connect(str(_db_path(self.folder)), config=_DB_CONFIG)) as db:
                    st_row = db.execute(
                        "SELECT status FROM orchestrator_runs WHERE project_id = ? AND run_id = ?",
                        [self.project_id, run_id],
                    ).fetchone()
                    if st_row and st_row[0] == "cancelled":
                        return self.get_run(run_id)
                    db.execute(
                        "UPDATE orchestrator_steps SET status = 'running', updated_at = ? WHERE project_id = ? AND run_id = ? AND step_index = ?",
                        [_now_iso(), self.project_id, run_id, step_idx],
                    )

            self.ledger.record_event(
                trace_id=trace_id,
                run_id=run_id,
                step_id=step_id,
                event_type="step_started",
                payload={"step_index": step_idx, "skill_id": skill_id, "provider_mode": provider_mode},
            )
            t0 = perf_counter()
            try:
                step_res = self._run_step(
                    skill_id=skill_id,
                    trace_id=trace_id,
                    provider_mode=provider_mode,
                    config=config,
                    context=context,
                    boundary_revision=boundary_rev,
                    project_version=project_ver,
                )
            except (StoreError, ContractError) as exc:
                dur_ms = max(0, int(round((perf_counter() - t0) * 1000.0)))
                err_code = getattr(exc, "code", str(exc))
                step_res = {
                    "status": "blocked" if err_code in ("COURSE_POLICY_VIOLATION", "OUTBOUND_CONSENT_REQUIRED") else "failed",
                    "reason_code": err_code,
                    "artifact_ref": None,
                    "output": {"error_code": err_code, "message": str(exc)},
                }
                self._persist_step_checkpoint(
                    run_id=run_id,
                    step_idx=step_idx,
                    step_status=step_res["status"],
                    reason_code=step_res["reason_code"],
                    artifact_ref=None,
                    duration_ms=dur_ms,
                    output=step_res["output"],
                    next_step_index=step_idx + 1,
                    context=context,
                    artifact_refs=artifact_refs,
                    run_status="failed" if step_res["status"] == "failed" else None,
                    error_code=err_code if step_res["status"] == "failed" else None,
                    error_message=str(exc) if step_res["status"] == "failed" else None,
                )
                self.ledger.record_event(
                    trace_id=trace_id,
                    run_id=run_id,
                    step_id=step_id,
                    event_type="step_failed",
                    level="WARNING",
                    duration_ms=dur_ms,
                    payload={"step_index": step_idx, "skill_id": skill_id, "error_code": err_code},
                )
                if step_res["status"] == "failed":
                    return self.get_run(run_id)
                current_idx = step_idx + 1
                if pause_after_step is not None and current_idx >= pause_after_step and current_idx < total_steps:
                    self._mark_paused(run_id, trace_id, current_idx)
                    return self.get_run(run_id)
                continue
            except Exception as exc:
                dur_ms = max(0, int(round((perf_counter() - t0) * 1000.0)))
                err_msg = f"{type(exc).__name__}: {exc}"[:240]
                self._persist_step_checkpoint(
                    run_id=run_id,
                    step_idx=step_idx,
                    step_status="failed",
                    reason_code="STEP_EXECUTION_ERROR",
                    artifact_ref=None,
                    duration_ms=dur_ms,
                    output={"error_code": "STEP_EXECUTION_ERROR", "message": err_msg},
                    next_step_index=step_idx,
                    context=context,
                    artifact_refs=artifact_refs,
                    run_status="failed",
                    error_code="STEP_EXECUTION_ERROR",
                    error_message=err_msg,
                )
                self.ledger.record_event(
                    trace_id=trace_id,
                    run_id=run_id,
                    step_id=step_id,
                    event_type="step_failed",
                    level="ERROR",
                    duration_ms=dur_ms,
                    payload={"step_index": step_idx, "skill_id": skill_id, "error_code": "STEP_EXECUTION_ERROR"},
                )
                return self.get_run(run_id)

            dur_ms = max(0, int(round((perf_counter() - t0) * 1000.0)))
            art_ref = step_res.get("artifact_ref")
            if art_ref:
                artifact_refs[skill_id] = str(art_ref)
            current_idx = step_idx + 1
            self._persist_step_checkpoint(
                run_id=run_id,
                step_idx=step_idx,
                step_status=str(step_res.get("status") or "ok"),
                reason_code=step_res.get("reason_code"),
                artifact_ref=art_ref,
                duration_ms=dur_ms,
                output=step_res.get("output") or {},
                next_step_index=current_idx,
                context=context,
                artifact_refs=artifact_refs,
            )
            self.ledger.record_event(
                trace_id=trace_id,
                run_id=run_id,
                step_id=step_id,
                event_type="step_completed",
                duration_ms=dur_ms,
                payload={
                    "step_index": step_idx,
                    "skill_id": skill_id,
                    "status": step_res.get("status"),
                    "reason_code": step_res.get("reason_code"),
                    "artifact_ref": art_ref,
                },
            )

            # Pause right after completing `pause_after_step` steps (when more steps remain)
            if pause_after_step is not None and current_idx >= pause_after_step and current_idx < total_steps:
                self._mark_paused(run_id, trace_id, current_idx)
                return self.get_run(run_id)

        # All steps finished!
        with _DB_LOCK:
            with closing(duckdb.connect(str(_db_path(self.folder)), config=_DB_CONFIG)) as db:
                db.execute(
                    """
                    UPDATE orchestrator_runs
                    SET status = 'completed', step_index = ?, pause_after_step = NULL, updated_at = ?
                    WHERE project_id = ? AND run_id = ?
                    """,
                    [total_steps, _now_iso(), self.project_id, run_id],
                )
        self.ledger.record_event(
            trace_id=trace_id,
            run_id=run_id,
            event_type="run_completed",
            payload={"step_index": total_steps, "total_steps": total_steps, "artifact_refs": artifact_refs},
        )
        return self.get_run(run_id)

    def _mark_paused(self, run_id: str, trace_id: str, step_index: int) -> None:
        with _DB_LOCK:
            with closing(duckdb.connect(str(_db_path(self.folder)), config=_DB_CONFIG)) as db:
                db.execute(
                    "UPDATE orchestrator_runs SET status = 'paused', step_index = ?, updated_at = ? WHERE project_id = ? AND run_id = ?",
                    [step_index, _now_iso(), self.project_id, run_id],
                )
        self.ledger.record_event(
            trace_id=trace_id,
            run_id=run_id,
            event_type="run_paused",
            payload={"step_index": step_index},
        )

    def _persist_step_checkpoint(
        self,
        *,
        run_id: str,
        step_idx: int,
        step_status: str,
        reason_code: str | None,
        artifact_ref: str | None,
        duration_ms: int,
        output: dict[str, Any],
        next_step_index: int,
        context: dict[str, Any],
        artifact_refs: dict[str, Any],
        run_status: str | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> None:
        now = _now_iso()
        with _DB_LOCK:
            with closing(duckdb.connect(str(_db_path(self.folder)), config=_DB_CONFIG)) as db:
                db.execute("BEGIN TRANSACTION")
                try:
                    db.execute(
                        """
                        UPDATE orchestrator_steps
                        SET status = ?, reason_code = ?, artifact_ref = ?, duration_ms = ?,
                            output_json = ?, updated_at = ?
                        WHERE project_id = ? AND run_id = ? AND step_index = ?
                        """,
                        [
                            step_status,
                            reason_code,
                            artifact_ref,
                            duration_ms,
                            _encode(output),
                            now,
                            self.project_id,
                            run_id,
                            step_idx,
                        ],
                    )
                    if run_status is not None:
                        db.execute(
                            """
                            UPDATE orchestrator_runs
                            SET status = ?, step_index = ?, context_json = ?, artifact_refs_json = ?,
                                error_code = ?, error_message = ?, updated_at = ?
                            WHERE project_id = ? AND run_id = ?
                            """,
                            [
                                run_status,
                                next_step_index,
                                _encode(context),
                                _encode(artifact_refs),
                                error_code,
                                error_message,
                                now,
                                self.project_id,
                                run_id,
                            ],
                        )
                    else:
                        db.execute(
                            """
                            UPDATE orchestrator_runs
                            SET step_index = ?, context_json = ?, artifact_refs_json = ?, updated_at = ?
                            WHERE project_id = ? AND run_id = ?
                            """,
                            [
                                next_step_index,
                                _encode(context),
                                _encode(artifact_refs),
                                now,
                                self.project_id,
                                run_id,
                            ],
                        )
                    db.execute("COMMIT")
                except Exception:
                    db.execute("ROLLBACK")
                    raise

    def _run_step(
        self,
        *,
        skill_id: str,
        trace_id: str,
        provider_mode: str,
        config: dict[str, Any],
        context: dict[str, Any],
        boundary_revision: str | None,
        project_version: int | None,
    ) -> dict[str, Any]:
        opt_in = bool(config.get("allow_remote_summary", False))
        public_data = bool(config.get("public_data_confirmed", False))

        if skill_id == "s2_diagnosis":
            return self._step_s2_diagnosis(
                trace_id=trace_id,
                provider_mode=provider_mode,
                config=config,
                context=context,
                boundary_revision=boundary_revision,
                project_version=project_version,
                opt_in=opt_in,
                public_data=public_data,
            )
        if skill_id == "s4_massing":
            return self._step_s4_massing(
                trace_id=trace_id,
                provider_mode=provider_mode,
                config=config,
                context=context,
                opt_in=opt_in,
                public_data=public_data,
            )
        if skill_id in _PLANNING_SOLVER_MODULES:
            return self._step_planning_solver(skill_id=skill_id, config=config, context=context)
        if skill_id == "sp2_rules":
            return self._step_sp2_rules(
                trace_id=trace_id,
                provider_mode=provider_mode,
                config=config,
                context=context,
                opt_in=opt_in,
                public_data=public_data,
            )
        if skill_id == "s5_negotiation":
            return self._step_s5_negotiation(
                trace_id=trace_id,
                provider_mode=provider_mode,
                config=config,
                context=context,
                opt_in=opt_in,
                public_data=public_data,
            )
        if skill_id == "s6_narrative":
            return self._step_s6_narrative(
                trace_id=trace_id,
                provider_mode=provider_mode,
                config=config,
                context=context,
                opt_in=opt_in,
                public_data=public_data,
            )
        raise StoreError("UNSUPPORTED_STEP_SKILL", 422)

    def _step_s2_diagnosis(
        self,
        *,
        trace_id: str,
        provider_mode: str,
        config: dict[str, Any],
        context: dict[str, Any],
        boundary_revision: str | None,
        project_version: int | None,
        opt_in: bool,
        public_data: bool,
    ) -> dict[str, Any]:
        from fastapi import HTTPException
        from desktop.backend.harness_sp2.s2_quantitative import (
            explain_diagnosis_with_deepseek,
            run_quantitative_diagnosis,
        )

        if self.engine is None or not boundary_revision or project_version is None:
            return {
                "status": "insufficient_data",
                "reason_code": "BOUNDARY_UNVERIFIED_OR_MISSING",
                "artifact_ref": None,
                "output": {
                    "status": "insufficient_data",
                    "reason_code": "BOUNDARY_UNVERIFIED_OR_MISSING",
                    "message": "当前工程尚未绑定已核实红线版本，跳过现状定量诊断。",
                },
            }
        try:
            receipt = run_quantitative_diagnosis(
                self.engine,
                self.project_id,
                boundary_revision,
                int(project_version),
                buffer_m=float(config.get("buffer_m") or 0.0),
            )
        except HTTPException as exc:
            return {
                "status": "insufficient_data",
                "reason_code": f"DIAGNOSIS_HTTP_{exc.status_code}",
                "artifact_ref": None,
                "output": {"status": "insufficient_data", "detail": str(exc.detail)},
            }

        ai_commentary = None
        if config.get("enable_ai_commentary"):
            ai_commentary = explain_diagnosis_with_deepseek(
                receipt,
                opt_in=opt_in,
                public_data=public_data,
                provider_mode=provider_mode,
                folder=self.folder,
                project_id=self.project_id,
                trace_id=trace_id,
            )

        metrics = receipt.get("metrics") or {}
        context["s2_metrics"] = {
            "road_count": metrics.get("road_count"),
            "priority_road_count": metrics.get("priority_road_count"),
            "mean_gvi_pct": metrics.get("mean_gvi_pct"),
            "mean_mpi_score": metrics.get("mean_mpi_score"),
            "survey_count": metrics.get("survey_count"),
        }
        return {
            "status": receipt.get("status", "ok"),
            "reason_code": receipt.get("reason_code", "OK"),
            "artifact_ref": receipt.get("artifact_ref"),
            "output": {
                "status": receipt.get("status"),
                "reason_code": receipt.get("reason_code"),
                "artifact_ref": receipt.get("artifact_ref"),
                "metrics": metrics,
                "survey_count": len(receipt.get("survey_items") or []),
                "ai_commentary": ai_commentary,
            },
        }

    def _step_s4_massing(
        self,
        *,
        trace_id: str,
        provider_mode: str,
        config: dict[str, Any],
        context: dict[str, Any],
        opt_in: bool,
        public_data: bool,
    ) -> dict[str, Any]:
        from desktop.backend.harness_s4.engine import (
            build_default_massing_variants,
            evaluate_massing_comparison,
            list_massing_parcels,
            propose_massing_params_with_deepseek,
        )

        parcel_geom = config.get("parcel_geojson")
        parcel_ref = str(config.get("parcel_ref") or "parcel_1")
        parcel_name = str(config.get("parcel_name") or parcel_ref)
        parcel_defaults: dict[str, Any] = {}
        protected: list[dict[str, Any]] = list(config.get("protected_geoms") or [])

        if parcel_geom is None and self.engine is not None:
            catalog = list_massing_parcels(self.engine, self.project_id, self.folder)
            parcels = catalog.get("parcels") or []
            protected = protected or list(catalog.get("protected_locks") or [])
            chosen = next((p for p in parcels if p["parcel_ref"] == config.get("parcel_ref")), None) if config.get("parcel_ref") else (parcels[0] if parcels else None)
            if chosen is not None:
                parcel_geom = chosen["geometry"]
                parcel_ref = chosen["parcel_ref"]
                parcel_name = chosen["name"]
                parcel_defaults = {k: v for k, v in (chosen.get("defaults") or {}).items() if v is not None}

        if not isinstance(parcel_geom, dict):
            return {
                "status": "insufficient_data",
                "reason_code": "NO_PARCEL_AVAILABLE",
                "artifact_ref": None,
                "output": {
                    "status": "insufficient_data",
                    "reason_code": "NO_PARCEL_AVAILABLE",
                    "message": "当前工程缺少可推敲地块几何，跳过 S4 体块推敲。",
                },
            }

        conditions = {**parcel_defaults, **(config.get("conditions") or {})}
        ai_meta = None
        if config.get("use_ai_massing"):
            proposal = propose_massing_params_with_deepseek(
                parcel_geom,
                conditions,
                design_goal=str(config.get("design_goal") or ""),
                has_protected_locks=bool(protected),
                opt_in=opt_in,
                public_data=public_data,
                provider_mode=provider_mode,
                folder=self.folder,
                project_id=self.project_id,
                trace_id=trace_id,
            )
            va = proposal["variant_a_params"]
            vb = proposal["variant_b_params"]
            origin = "ai"
            ai_meta = {"provider": proposal.get("provider"), "model": proposal.get("model"), "usage": proposal.get("usage")}
        else:
            defaults = build_default_massing_variants(conditions)
            va = config.get("variant_a") or defaults["variant_a"]
            vb = config.get("variant_b") or defaults["variant_b"]
            origin = "human"

        comp = evaluate_massing_comparison(
            self.engine,
            self.project_id,
            parcel_geom,
            parcel_ref,
            parcel_name,
            conditions,
            va,
            vb,
            origin=origin,
            protected_geoms=protected,
            auto_repair=bool(config.get("auto_repair", True)),
            include_rag=False,
        )
        sel = "variant_b" if str(config.get("selected_variant") or "A").upper() == "B" else "variant_a"
        chosen_var = comp.get(sel) or comp.get("variant_a") or {}
        m = chosen_var.get("metrics") or {}
        art_ref = "mass_" + digest([self.project_id, parcel_ref, m])[:16]

        context["parcel_ref"] = parcel_ref
        context["parcel_geojson"] = parcel_geom
        context["planning_conditions"] = comp.get("conditions") or conditions
        context["s4_metrics"] = {
            "far": m.get("far"),
            "building_density_pct": m.get("building_density_pct"),
            "height_m": m.get("max_height_m"),
            "green_ratio_pct": m.get("green_ratio_pct"),
            "setback_m": m.get("actual_min_setback_m"),
            "protected_conflict_count": m.get("protected_conflict_count"),
            "discussion_removal_ratio_pct": m.get("demolition_ratio_pct"),
        }
        context["s4_volumes_fc"] = chosen_var.get("features") or {"type": "FeatureCollection", "features": []}

        return {
            "status": chosen_var.get("status", comp.get("status", "ok")),
            "reason_code": chosen_var.get("reason_code", "OK"),
            "artifact_ref": art_ref,
            "output": {
                "status": chosen_var.get("status"),
                "reason_code": chosen_var.get("reason_code"),
                "parcel_ref": parcel_ref,
                "parcel_name": parcel_name,
                "selected_variant": "B" if sel == "variant_b" else "A",
                "metrics": m,
                "violations": chosen_var.get("violations") or [],
                "repair_rounds_used": chosen_var.get("repair_rounds_used", 0),
                "ai_meta": ai_meta,
            },
        }

    def _step_planning_solver(
        self,
        *,
        skill_id: str,
        config: dict[str, Any],
        context: dict[str, Any],
    ) -> dict[str, Any]:
        mod_name = _PLANNING_SOLVER_MODULES[skill_id]
        try:
            mod = importlib.import_module(mod_name)
        except ModuleNotFoundError:
            return {
                "status": "skipped",
                "reason_code": "SOLVER_NOT_INSTALLED",
                "artifact_ref": None,
                "output": {
                    "status": "skipped",
                    "reason_code": "SOLVER_NOT_INSTALLED",
                    "solver": skill_id,
                    "installed": False,
                    "message": f"专业规划求解器 {skill_id} 尚未安装，已安全跳过。",
                },
            }

        solver_cfg = dict(config.get(skill_id) or {})
        result: dict[str, Any] | None = None

        if skill_id == "sunlight_fire":
            fn = _find_callable(mod, ("solve_sunlight_and_fire", "evaluate_sunlight_and_fire", "run_sunlight_fire"))
            buildings = solver_cfg.get("buildings") or _extract_buildings_from_massing_fc(context.get("s4_volumes_fc"))
            if fn is None:
                return {"status": "skipped", "reason_code": "SOLVER_ENTRYPOINT_MISSING", "artifact_ref": None, "output": {"installed": True}}
            if not buildings:
                return {
                    "status": "insufficient_data",
                    "reason_code": "NO_BUILDINGS_FOR_SOLVER",
                    "artifact_ref": None,
                    "output": {"status": "insufficient_data", "reason_code": "NO_BUILDINGS_FOR_SOLVER"},
                }
            result = _call_with_matching_kwargs(
                fn,
                {
                    "engine": self.engine,
                    "project_id": self.project_id,
                    "folder": self.folder,
                    "buildings": buildings,
                    "parcel_boundary": solver_cfg.get("parcel_boundary") or solver_cfg.get("parcel_geojson") or context.get("parcel_geojson"),
                    "parcel_geojson": solver_cfg.get("parcel_geojson") or context.get("parcel_geojson"),
                    **solver_cfg,
                },
            )
        elif skill_id == "three_lines":
            fn = _find_callable(mod, ("solve_three_lines_compliance", "evaluate_three_lines", "run_three_lines"))
            parcels = solver_cfg.get("parcels")
            fallback_geom = context.get("parcel_geojson") if isinstance(context.get("parcel_geojson"), dict) else (
                config.get("parcel_geojson") if isinstance(config.get("parcel_geojson"), dict) else None
            )
            if not parcels and fallback_geom is not None:
                pref = context.get("parcel_ref") or config.get("parcel_ref") or "parcel_1"
                parcels = [{"parcel_id": pref, "parcel_ref": pref, "geometry": fallback_geom}]
            if fn is None:
                return {"status": "skipped", "reason_code": "SOLVER_ENTRYPOINT_MISSING", "artifact_ref": None, "output": {"installed": True}}
            if not parcels:
                return {
                    "status": "insufficient_data",
                    "reason_code": "NO_PARCELS_FOR_THREE_LINES",
                    "artifact_ref": None,
                    "output": {"status": "insufficient_data", "reason_code": "NO_PARCELS_FOR_THREE_LINES"},
                }
            result = _call_with_matching_kwargs(
                fn,
                {
                    "engine": self.engine,
                    "project_id": self.project_id,
                    "folder": self.folder,
                    "parcels": parcels,
                    **solver_cfg,
                },
            )
        elif skill_id == "district_fabric":
            fn = _find_callable(mod, ("solve_district_fabric", "evaluate_district_fabric", "run_district_fabric"))
            parcels = solver_cfg.get("parcels")
            fallback_geom = context.get("parcel_geojson") if isinstance(context.get("parcel_geojson"), dict) else (
                config.get("parcel_geojson") if isinstance(config.get("parcel_geojson"), dict) else None
            )
            if not parcels and fallback_geom is not None:
                s4m = context.get("s4_metrics") or {}
                pref = context.get("parcel_ref") or config.get("parcel_ref") or "parcel_1"
                parcels = [{
                    "parcel_id": pref,
                    "parcel_ref": pref,
                    "geometry": fallback_geom,
                    "far": s4m.get("far"),
                    "building_density_pct": s4m.get("building_density_pct"),
                }]
            if fn is None:
                return {"status": "skipped", "reason_code": "SOLVER_ENTRYPOINT_MISSING", "artifact_ref": None, "output": {"installed": True}}
            if not parcels:
                return {
                    "status": "insufficient_data",
                    "reason_code": "NO_PARCELS_FOR_DISTRICT_FABRIC",
                    "artifact_ref": None,
                    "output": {"status": "insufficient_data", "reason_code": "NO_PARCELS_FOR_DISTRICT_FABRIC"},
                }
            result = _call_with_matching_kwargs(
                fn,
                {
                    "engine": self.engine,
                    "project_id": self.project_id,
                    "folder": self.folder,
                    "parcels": parcels,
                    "buildings": solver_cfg.get("buildings") or _extract_buildings_from_massing_fc(context.get("s4_volumes_fc")),
                    **solver_cfg,
                },
            )
        elif skill_id == "rural_village":
            fn = _find_callable(mod, ("solve_rural_village_plan", "evaluate_rural_village", "run_rural_village"))
            if fn is None:
                return {"status": "skipped", "reason_code": "SOLVER_ENTRYPOINT_MISSING", "artifact_ref": None, "output": {"installed": True}}
            if not solver_cfg:
                return {
                    "status": "insufficient_data",
                    "reason_code": "NO_RURAL_INPUTS",
                    "artifact_ref": None,
                    "output": {"status": "insufficient_data", "reason_code": "NO_RURAL_INPUTS"},
                }
            result = _call_with_matching_kwargs(
                fn,
                {
                    "engine": self.engine,
                    "project_id": self.project_id,
                    "folder": self.folder,
                    **solver_cfg,
                },
            )

        res_dict = result if isinstance(result, dict) else {"status": "ok", "result": result}
        st = str(res_dict.get("status") or "ok")
        rc = str(res_dict.get("reason_code") or ("OK" if st == "ok" else st.upper()))
        art_ref = str(
            res_dict.get("receipt_id")
            or res_dict.get("plan_id")
            or res_dict.get("artifact_ref")
            or f"{skill_id}_{digest([self.project_id, st, rc])[:12]}"
        )
        # Forward statutory solver metrics into shared context for downstream sp2_rules & s6_narrative
        solver_metrics = dict(context.get("solver_metrics") or {})
        if skill_id == "sunlight_fire":
            sl = res_dict.get("sunlight") or {}
            if sl.get("min_sunshine_hours") is not None:
                solver_metrics["min_sunshine_hours"] = sl["min_sunshine_hours"]
            fs = res_dict.get("fire_separation") or {}
            if fs.get("violation_count") is not None:
                solver_metrics["fire_violation_count"] = fs["violation_count"]
        elif skill_id == "three_lines":
            ch = res_dict.get("checks") or {}
            pf_ov = (ch.get("permanent_farmland") or {}).get("overlap_area_m2")
            ec_ov = (ch.get("ecological_redline") or {}).get("overlap_area_m2")
            if pf_ov is not None or ec_ov is not None:
                solver_metrics["redline_overlap_m2"] = round(float(pf_ov or 0.0) + float(ec_ov or 0.0), 2)
        elif skill_id == "rural_village":
            hc = res_dict.get("homestead_check") or {}
            fb = res_dict.get("farmland_balance") or {}
            if hc.get("max_homestead_footprint_m2") is not None:
                solver_metrics["max_homestead_footprint_m2"] = hc["max_homestead_footprint_m2"]
            if hc.get("homestead_cap_m2") is not None:
                cond_ctx = dict(context.get("planning_conditions") or {})
                cond_ctx.setdefault("homestead_cap_m2", hc["homestead_cap_m2"])
                context["planning_conditions"] = cond_ctx
            if fb.get("net_balance_m2") is not None:
                solver_metrics["farmland_balance_net_m2"] = fb["net_balance_m2"]
                solver_metrics["farmland_net_balance_m2"] = fb["net_balance_m2"]
        context["solver_metrics"] = solver_metrics
        context[f"{skill_id}_result"] = {
            "status": st,
            "reason_code": rc,
            "receipt_id": art_ref,
            "summary": res_dict.get("summary") or res_dict.get("metrics") or {},
        }
        return {
            "status": st,
            "reason_code": rc,
            "artifact_ref": art_ref,
            "output": res_dict,
        }

    def _step_sp2_rules(
        self,
        *,
        trace_id: str,
        provider_mode: str,
        config: dict[str, Any],
        context: dict[str, Any],
        opt_in: bool,
        public_data: bool,
    ) -> dict[str, Any]:
        from desktop.backend.harness_sp2.rules_engine import (
            evaluate_rules_and_rag,
            explain_rules_with_deepseek,
        )

        merged_metrics: dict[str, Any] = {}
        if isinstance(context.get("s4_metrics"), dict):
            merged_metrics.update({k: v for k, v in context["s4_metrics"].items() if v is not None})
        if isinstance(context.get("solver_metrics"), dict):
            merged_metrics.update({k: v for k, v in context["solver_metrics"].items() if v is not None})
        if isinstance(config.get("metrics"), dict):
            merged_metrics.update(config["metrics"])

        merged_cond = {
            **(context.get("planning_conditions") or {}),
            **(config.get("planning_conditions") or config.get("conditions") or {}),
        }
        inferred_skill = (
            "rural_village"
            if ("rural_village_result" in context or context.get("pipeline_id") == "rural_village_plan")
            else "massing_study"
        )
        rules_skill = str(config.get("rules_skill_id") or inferred_skill)
        res = evaluate_rules_and_rag(
            self.engine,
            self.project_id,
            skill_id=rules_skill,
            metrics=merged_metrics,
            planning_conditions=merged_cond,
            rag_query=config.get("rag_query"),
            top_k=int(config.get("top_k") or 5),
        )
        ai_commentary = None
        if config.get("enable_ai_commentary"):
            ai_commentary = explain_rules_with_deepseek(
                res,
                opt_in=opt_in,
                public_data=public_data,
                provider_mode=provider_mode,
                folder=self.folder,
                project_id=self.project_id,
                trace_id=trace_id,
            )

        context["rules_summary"] = res.get("summary") or {}
        art_ref = "rules_" + digest([self.project_id, rules_skill, res.get("summary")])[:16]
        return {
            "status": res.get("status", "ok"),
            "reason_code": res.get("reason_code", "OK"),
            "artifact_ref": art_ref,
            "output": {
                "status": res.get("status"),
                "reason_code": res.get("reason_code"),
                "summary": res.get("summary"),
                "retrieval_status": res.get("retrieval_status"),
                "retrieved_clause_count": len(res.get("retrieved_clauses") or []),
                "rule_results": res.get("rule_results") or [],
                "ai_commentary": ai_commentary,
            },
        }

    def _step_s5_negotiation(
        self,
        *,
        trace_id: str,
        provider_mode: str,
        config: dict[str, Any],
        context: dict[str, Any],
        opt_in: bool,
        public_data: bool,
    ) -> dict[str, Any]:
        from desktop.backend.harness_s5.negotiation import (
            NegotiationStore,
            evaluate_negotiation_round,
            mediate_negotiation_with_deepseek,
        )

        demands = NegotiationStore(self.folder, self.project_id).list_demands()
        va_acts = config.get("variant_a_actions") or []
        vb_acts = config.get("variant_b_actions") or []
        res = evaluate_negotiation_round(demands, va_acts, vb_acts)
        mediation = None
        if config.get("enable_ai_commentary") and demands:
            mediation = mediate_negotiation_with_deepseek(
                res,
                opt_in=opt_in,
                public_data=public_data,
                provider_mode=provider_mode,
                folder=self.folder,
                project_id=self.project_id,
                trace_id=trace_id,
            )
        context["negotiation_summary"] = {
            "demand_count": len(demands),
            "variant_a_satisfaction_pct": ((res.get("variant_a") or {}).get("summary") or {}).get("satisfaction_rate_pct"),
            "variant_b_satisfaction_pct": ((res.get("variant_b") or {}).get("summary") or {}).get("satisfaction_rate_pct"),
        }
        art_ref = "neg_" + digest([self.project_id, len(demands), res.get("status")])[:16]
        return {
            "status": res.get("status", "insufficient_data"),
            "reason_code": "OK" if demands else "NO_STAKEHOLDER_DEMANDS",
            "artifact_ref": art_ref,
            "output": {
                "status": res.get("status"),
                "demand_count": len(demands),
                "variant_a_summary": (res.get("variant_a") or {}).get("summary"),
                "variant_b_summary": (res.get("variant_b") or {}).get("summary"),
                "mediation": mediation,
            },
        }

    def _step_s6_narrative(
        self,
        *,
        trace_id: str,
        provider_mode: str,
        config: dict[str, Any],
        context: dict[str, Any],
        opt_in: bool,
        public_data: bool,
    ) -> dict[str, Any]:
        from desktop.backend.harness_s6.narrative_v5 import (
            draft_narrative_with_deepseek,
            verify_and_fill_narrative,
        )

        receipt: dict[str, Any] = {}
        s4m = context.get("s4_metrics") or {}
        if s4m:
            receipt.update({
                "far": s4m.get("far"),
                "building_density_pct": s4m.get("building_density_pct"),
                "max_height_m": s4m.get("height_m"),
                "green_ratio_pct": s4m.get("green_ratio_pct"),
                "demolition_ratio_pct": s4m.get("discussion_removal_ratio_pct"),
            })
        s2m = context.get("s2_metrics") or {}
        if s2m:
            receipt["mean_gvi_pct"] = s2m.get("mean_gvi_pct")
        solm = context.get("solver_metrics") or {}
        if solm:
            receipt.update(solm)
        if isinstance(config.get("metric_receipt"), dict):
            receipt.update(config["metric_receipt"])
        if not receipt:
            receipt = {"far": None, "mean_gvi_pct": None}

        units = {
            "building_density_pct": "%",
            "max_height_m": "m",
            "green_ratio_pct": "%",
            "demolition_ratio_pct": "%",
            "mean_gvi_pct": "%",
            **(config.get("units") or {}),
        }
        if config.get("enable_ai_narrative"):
            out = draft_narrative_with_deepseek(
                receipt,
                units=units,
                context_summary=str(config.get("context_summary") or "L4 多技能编排核验说明书草稿"),
                project_id=self.project_id,
                opt_in=opt_in,
                public_data=public_data,
                provider_mode=provider_mode,
                folder=self.folder,
                trace_id=trace_id,
            )
        else:
            out = verify_and_fill_narrative(
                str(config.get("template_text") or ""),
                receipt,
                units=units,
                origin="human",
                project_id=self.project_id,
            )
        art_ref = "nar_" + digest([self.project_id, receipt, out.get("rendered_body")])[:16]
        return {
            "status": out.get("status", "ok"),
            "reason_code": "OK",
            "artifact_ref": art_ref,
            "output": out,
        }
