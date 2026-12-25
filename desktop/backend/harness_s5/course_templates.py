"""Teacher Course Brief Templates (JSON/YAML) & Student Attribution / Decision Audit Package."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

import duckdb
import yaml

from desktop.backend.harness_s6.compliance import build_gb45438_metadata
from desktop.backend.harness_sp1.store import (
    ALLOWED_SKILLS,
    StoreError,
    _DB_CONFIG,
    _DB_LOCK,
    _check_ref,
    _db_path,
    _encode,
    _init_tables,
)

COURSE_TEMPLATE_SCHEMA = "ud.course_brief.v1"
ALLOWED_AI_MODES = frozenset({"manual_only", "local_only", "deepseek_redacted"})


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _safe_json_dict(raw: Any) -> dict[str, Any] | None:
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        parsed = json.loads(raw)
    except Exception:
        return None
    return parsed if isinstance(parsed, dict) else None


def _table_exists_ro(db: duckdb.DuckDBPyConnection, table_name: str) -> bool:
    row = db.execute(
        """
        SELECT 1 FROM information_schema.tables
        WHERE table_catalog = current_database() AND table_schema = 'main' AND table_name = ?
        LIMIT 1
        """,
        [table_name],
    ).fetchone()
    return row is not None


def _init_course_tables(db: duckdb.DuckDBPyConnection) -> None:
    _init_tables(db)
    db.execute("""
        CREATE TABLE IF NOT EXISTS course_brief_templates (
            project_id VARCHAR PRIMARY KEY,
            template_id VARCHAR NOT NULL,
            template_json VARCHAR NOT NULL,
            updated_at VARCHAR NOT NULL
        )
    """)


def build_default_course_template(course_title: str = "城市更新与存量空间设计综合课程") -> dict[str, Any]:
    return {
        "schema_version": COURSE_TEMPLATE_SCHEMA,
        "template_id": "ud_studio_renewal_2026",
        "course_title": course_title,
        "instructor": "课程组",
        "semester": "2026-Autumn",
        "scope_policy": {
            "require_verified_boundary": True,
            "max_area_km2": 2.0,
            "locked_crs_modes": ["cgcs2000_3deg"],
        },
        "required_evidence": ["heritage_list_check", "field_photo_backfill", "street_gvi_sample"],
        "enabled_skills": ["renewal_variants", "street_diagnosis", "massing_study", "negotiation"],
        "allowed_ai_modes": ["manual_only", "deepseek_redacted"],
        "required_deliverables": ["thematic_board_pdf", "verifier5_docx", "cgcs2000_gpkg", "negotiation_matrix"],
        "grading_rubric_notes": "需完整呈现现状核实证据链、控规校核过程及人机署名占比。",
    }


def validate_course_template(raw: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("课程任务书模板必须为 JSON/YAML 对象。")
    if raw.get("schema_version") != COURSE_TEMPLATE_SCHEMA:
        raise ValueError(f"任务书模板 schema_version 必须为 {COURSE_TEMPLATE_SCHEMA}。")
    tid = _check_ref(str(raw.get("template_id") or ""), "INVALID_TEMPLATE_ID")
    title = str(raw.get("course_title") or "").strip()[:120]
    if not title:
        raise ValueError("课程名称 course_title 不能为空。")

    skills = [str(s) for s in (raw.get("enabled_skills") or [])]
    if not skills or any(s not in ALLOWED_SKILLS for s in skills):
        raise ValueError(f"enabled_skills 包含不支持的技能或为空（允许：{sorted(ALLOWED_SKILLS)}）。")

    ai_modes = [str(m) for m in (raw.get("allowed_ai_modes") or [])]
    if not ai_modes or any(m not in ALLOWED_AI_MODES for m in ai_modes):
        raise ValueError(f"allowed_ai_modes 包含不支持的 AI 模式（允许：{sorted(ALLOWED_AI_MODES)}）。")

    scope = raw.get("scope_policy") if isinstance(raw.get("scope_policy"), dict) else {}
    max_km2 = float(scope.get("max_area_km2") or 2.0)
    if not (0.01 <= max_km2 <= 50.0):
        raise ValueError("scope_policy.max_area_km2 必须在 0.01–50.0 km² 之间。")

    return {
        "schema_version": COURSE_TEMPLATE_SCHEMA,
        "template_id": tid,
        "course_title": title,
        "instructor": str(raw.get("instructor") or "").strip()[:60],
        "semester": str(raw.get("semester") or "").strip()[:40],
        "scope_policy": {
            "require_verified_boundary": bool(scope.get("require_verified_boundary", True)),
            "max_area_km2": round(max_km2, 3),
            "locked_crs_modes": [str(x) for x in (scope.get("locked_crs_modes") or ["cgcs2000_3deg"])][:4],
        },
        "required_evidence": [str(x).strip()[:64] for x in (raw.get("required_evidence") or []) if str(x).strip()][:20],
        "enabled_skills": list(dict.fromkeys(skills)),
        "allowed_ai_modes": list(dict.fromkeys(ai_modes)),
        "required_deliverables": [str(x).strip()[:64] for x in (raw.get("required_deliverables") or []) if str(x).strip()][:20],
        "grading_rubric_notes": str(raw.get("grading_rubric_notes") or "").strip()[:400],
    }


def parse_course_template(raw_text: str, fmt: str = "yaml") -> dict[str, Any]:
    f = str(fmt or "yaml").strip().lower()
    if f == "json":
        obj = json.loads(raw_text)
    elif f in ("yaml", "yml"):
        obj = yaml.safe_load(raw_text)
    else:
        raise ValueError("模板格式仅支持 json 或 yaml。")
    return validate_course_template(obj)


def export_course_template(template: dict[str, Any], fmt: str = "yaml") -> str:
    clean = validate_course_template(template)
    f = str(fmt or "yaml").strip().lower()
    if f == "json":
        return json.dumps(clean, ensure_ascii=False, indent=2)
    if f in ("yaml", "yml"):
        return yaml.safe_dump(clean, allow_unicode=True, sort_keys=False)
    raise ValueError("导出格式仅支持 json 或 yaml。")


class CourseTemplateStore:
    """Persists active Teacher Course Brief Template in harness-proposals.duckdb."""

    def __init__(self, folder: Path | str, project_id: str):
        self.folder = Path(folder)
        self.project_id = _check_ref(project_id, "INVALID_PROJECT_ID")

    def save_template(self, raw_template: dict[str, Any]) -> dict[str, Any]:
        clean = validate_course_template(raw_template)
        now = _now_iso()
        with _DB_LOCK:
            with closing(duckdb.connect(str(_db_path(self.folder)), config=_DB_CONFIG)) as db:
                _init_course_tables(db)
                db.execute(
                    """
                    INSERT OR REPLACE INTO course_brief_templates(project_id, template_id, template_json, updated_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    [self.project_id, clean["template_id"], _encode(clean), now],
                )
        return {"project_id": self.project_id, "template": clean, "updated_at": now}

    def get_template(self) -> dict[str, Any] | None:
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return None
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "course_brief_templates"):
                    return None
                row = db.execute(
                    "SELECT template_json, updated_at FROM course_brief_templates WHERE project_id = ?",
                    [self.project_id],
                ).fetchone()
                if row is None:
                    return None
                tpl = _safe_json_dict(row[0])
                if tpl is None:
                    return None
                return {"project_id": self.project_id, "template": tpl, "updated_at": row[1]}


def enforce_course_policy(
    folder: Path | str,
    project_id: str,
    *,
    skill_id: str | None = None,
    ai_mode: str | None = None,
    crs_mode: str | None = None,
) -> dict[str, Any] | None:
    """Enforce active Teacher Course Brief policy at runtime.

    Raises `StoreError("COURSE_POLICY_VIOLATION", 403)` when an active teacher template
    forbids the requested `skill_id`, `ai_mode` (e.g. `manual_only` blocking `deepseek_redacted`),
    or `crs_mode` (if `scope_policy.locked_crs_modes` is configured).
    Returns the active template dict if present, or None when no course template is bound.
    """
    rec = CourseTemplateStore(folder, project_id).get_template()
    if rec is None:
        return None
    tpl = rec.get("template") or {}

    if skill_id is not None:
        enabled_skills = tpl.get("enabled_skills") or []
        if enabled_skills and skill_id not in enabled_skills:
            raise StoreError("COURSE_POLICY_VIOLATION", 403)

    if ai_mode is not None:
        allowed_modes = tpl.get("allowed_ai_modes") or []
        if allowed_modes and ai_mode not in allowed_modes:
            raise StoreError("COURSE_POLICY_VIOLATION", 403)

    if crs_mode is not None:
        locked_crs = (tpl.get("scope_policy") or {}).get("locked_crs_modes") or []
        if locked_crs and crs_mode not in locked_crs:
            raise StoreError("COURSE_POLICY_VIOLATION", 403)

    return tpl


def build_student_submission_audit(folder: Path | str, project_id: str) -> dict[str, Any]:
    """Build teacher-grade student attribution scorecard (human/ai_edited/ai shares + decision audit chain)."""
    pid = _check_ref(project_id, "INVALID_PROJECT_ID")
    counts = {"human": 0, "ai_edited": 0, "ai": 0}
    audit_chain: list[dict[str, Any]] = []
    completed_skills: set[str] = set()
    field_evidence_count = 0
    active_template: dict[str, Any] | None = None

    with _DB_LOCK:
        path = _db_path(Path(folder))
        if path.exists():
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                existing_tables = {
                    str(r[0]) for r in db.execute(
                        "SELECT table_name FROM information_schema.tables WHERE table_catalog = current_database() AND table_schema = 'main'"
                    ).fetchall()
                }
                if "course_brief_templates" in existing_tables:
                    tpl_row = db.execute(
                        "SELECT template_json FROM course_brief_templates WHERE project_id = ?", [pid]
                    ).fetchone()
                    if tpl_row:
                        active_template = _safe_json_dict(tpl_row[0])

                # 1. Proposal tree nodes
                if "proposal_tree_nodes" in existing_tables:
                    for nid, skill_id, title, origin, status, ts in db.execute(
                        "SELECT node_id, skill_id, title, origin, status, created_at FROM proposal_tree_nodes WHERE project_id = ? ORDER BY created_at ASC",
                        [pid],
                    ).fetchall():
                        org = origin if origin in counts else "human"
                        counts[org] += 1
                        completed_skills.add(str(skill_id))
                        audit_chain.append({
                            "event_type": "proposal_node",
                            "ref": nid,
                            "skill_id": skill_id,
                            "title": title,
                            "origin": org,
                            "status": status,
                            "timestamp": ts,
                        })

                # 2. Working anchors
                if "working_anchors" in existing_tables:
                    for aid, kind, label, props_raw, ts in db.execute(
                        "SELECT anchor_id, kind, label, properties_json, created_at FROM working_anchors WHERE project_id = ? ORDER BY created_at ASC",
                        [pid],
                    ).fetchall():
                        props = _safe_json_dict(props_raw) or {}
                        org = props.get("origin") if props.get("origin") in counts else "human"
                        counts[org] += 1
                        audit_chain.append({
                            "event_type": "working_anchor",
                            "ref": aid,
                            "skill_id": "light_editor",
                            "title": f"{kind}: {label}",
                            "origin": org,
                            "status": "verified" if props.get("verified") else "unverified",
                            "timestamp": ts,
                        })

                # 3. Field survey backfill records
                if "field_survey_records" in existing_tables:
                    for rid, tref, vst, notes, ts in db.execute(
                        "SELECT record_id, target_ref, verification_status, notes, created_at FROM field_survey_records WHERE project_id = ? ORDER BY created_at ASC",
                        [pid],
                    ).fetchall():
                        field_evidence_count += 1
                        counts["human"] += 1
                        audit_chain.append({
                            "event_type": "field_backfill",
                            "ref": rid,
                            "skill_id": "street_diagnosis",
                            "title": f"现场回填 {tref}: {(notes or '')[:48]}",
                            "origin": "human",
                            "status": vst,
                            "timestamp": ts,
                        })

    audit_chain.sort(key=lambda e: (str(e.get("timestamp") or ""), str(e.get("ref") or "")))
    total = counts["human"] + counts["ai_edited"] + counts["ai"]
    shares = {
        "total_actions": total,
        "human_count": counts["human"],
        "ai_edited_count": counts["ai_edited"],
        "ai_count": counts["ai"],
        "human_pct": round(counts["human"] / total * 100.0, 2) if total > 0 else None,
        "ai_edited_pct": round(counts["ai_edited"] / total * 100.0, 2) if total > 0 else None,
        "ai_pct": round(counts["ai"] / total * 100.0, 2) if total > 0 else None,
        "status": "ok" if total > 0 else "insufficient_data",
    }

    policy_violations: list[str] = []
    missing_skills: list[str] = []
    if active_template:
        if active_template.get("allowed_ai_modes") == ["manual_only"] and (counts["ai"] > 0 or counts["ai_edited"] > 0):
            policy_violations.append("课程任务书锁定仅手工模式（manual_only），但检测到 AI 署名动作。")
        for req_skill in (active_template.get("enabled_skills") or []):
            if req_skill not in completed_skills:
                missing_skills.append(req_skill)
        if "field_photo_backfill" in (active_template.get("required_evidence") or []) and field_evidence_count == 0:
            policy_violations.append("缺少课程任务书要求的现场照片补调研回填记录（field_photo_backfill）。")

    overall_origin = "ai_edited" if counts["ai_edited"] > 0 else ("ai" if counts["ai"] > 0 else "human")
    gb_meta = build_gb45438_metadata(origin=overall_origin, content_type="submission_audit", content_text=json.dumps(shares, sort_keys=True), project_id=pid)

    return {
        "status": "ok",
        "project_id": pid,
        "template_id": active_template.get("template_id") if active_template else None,
        "attribution": shares,
        "completed_skills": sorted(completed_skills),
        "missing_template_skills": missing_skills,
        "field_evidence_count": field_evidence_count,
        "policy_violations": policy_violations,
        "policy_compliant": len(policy_violations) == 0,
        "decision_audit_chain": audit_chain,
        "gb45438": gb_meta,
    }
