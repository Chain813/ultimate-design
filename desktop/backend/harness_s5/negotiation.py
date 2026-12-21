"""SP5 S5 Stakeholder Negotiation Engine: stable_uid-bound demands, bidirectional traceability matrix & mediation.

Persists solely inside <project_dir>/harness-proposals.duckdb; never mutates workspace.duckdb.
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import http.client
import json
from pathlib import Path
from typing import Any
from uuid import uuid4

import duckdb

from desktop.backend.harness_r0.contracts import ContractError, MAX_REPLY_BYTES, canonical, digest, strict_json
from desktop.backend.harness_r0.provider import _DEEPSEEK_PATH, _deepseek_profile
from desktop.backend.harness_sp1.store import (
    ProposalTreeStore,
    StoreError,
    _DB_CONFIG,
    _DB_LOCK,
    _check_ref,
    _db_path,
    _encode,
    _init_tables,
)
from desktop.backend.harness_sp2.rules_engine import LEGAL_DISCLAIMER, verify_and_filter_commentary

S5_NEGOTIATION_REV = "s5-negotiation.v1"
STAKEHOLDER_GROUPS = frozenset({"resident", "merchant", "government", "heritage_expert", "developer"})
DEMAND_PRIORITIES = frozenset({"must", "high", "normal"})
DEMAND_INTENTS = frozenset({"preserve", "open_access", "add_service", "limit_height", "business_vitality", "other"})

# Deterministic intent-vs-action compatibility rules
_CONFLICT_OPS: dict[str, set[str]] = {
    "preserve": {"discuss_removal", "demolish", "high_intensity_redevelop"},
    "limit_height": {"high_intensity_redevelop", "tower_upgrade", "massing_high"},
    "open_access": {"close_gate", "enclose_courtyard"},
    "business_vitality": {"close_commercial", "discuss_removal"},
}
_ADDRESS_OPS: dict[str, set[str]] = {
    "preserve": {"repair", "preserve", "heritage_protect", "reuse"},
    "open_access": {"open_gate", "open_courtyard", "pedestrian_link", "street_upgrade"},
    "add_service": {"add_pocket_park", "add_facility", "reuse", "community_center"},
    "limit_height": {"low_rise_massing", "repair", "courtyard_massing"},
    "business_vitality": {"reuse", "ground_floor_retail", "podium_activate", "street_upgrade"},
    "other": {"repair", "reuse", "open_gate", "add_pocket_park", "add_facility"},
}

_DEEPSEEK_S5_SYSTEM = """你是城市更新多方诉求协商调解助手，严格只返回 1 个 JSON 对象，不得包含 Markdown 围栏或多余键名。
必须返回精确结构：
{"summary":"不超过140字的纯定性多方协调折中建议","cited_demand_ids":["dem_1"],"cited_clause_ids":["act_1"]}
硬性约束：
1. cited_demand_ids 中的每一项必须完全来自输入 allowed_demand_ids；
2. cited_clause_ids 用于填写引用的动作代号，每一项必须完全来自输入 allowed_action_refs；
3. summary 严禁包含任何阿拉伯数字、中文数字、百分比、面积或金额，仅给出纯定性协商折中方向。"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _init_s5_tables(db: duckdb.DuckDBPyConnection) -> None:
    _init_tables(db)
    db.execute("""
        CREATE TABLE IF NOT EXISTS negotiation_demands (
            project_id VARCHAR NOT NULL,
            demand_id VARCHAR NOT NULL,
            stakeholder_group VARCHAR NOT NULL,
            stakeholder_label VARCHAR NOT NULL,
            target_stable_uid VARCHAR NOT NULL,
            priority VARCHAR NOT NULL,
            intent VARCHAR NOT NULL,
            summary VARCHAR NOT NULL,
            evidence_ref VARCHAR,
            created_at VARCHAR NOT NULL,
            PRIMARY KEY (project_id, demand_id)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS negotiation_rounds (
            project_id VARCHAR NOT NULL,
            round_id VARCHAR NOT NULL,
            round_no BIGINT NOT NULL,
            title VARCHAR NOT NULL,
            origin VARCHAR NOT NULL,
            result_json VARCHAR NOT NULL,
            tree_node_id VARCHAR,
            created_at VARCHAR NOT NULL,
            PRIMARY KEY (project_id, round_id)
        )
    """)


class NegotiationStore:
    """Persists anchor-bound stakeholder demands and negotiation rounds in harness-proposals.duckdb."""

    def __init__(self, folder: Path | str, project_id: str):
        self.folder = Path(folder)
        self.project_id = _check_ref(project_id, "INVALID_PROJECT_ID")

    def add_demand(
        self,
        *,
        stakeholder_group: str,
        stakeholder_label: str,
        target_stable_uid: str,
        priority: str,
        intent: str,
        summary: str,
        evidence_ref: str | None = None,
    ) -> dict[str, Any]:
        if stakeholder_group not in STAKEHOLDER_GROUPS:
            raise StoreError("INVALID_STAKEHOLDER_GROUP")
        if priority not in DEMAND_PRIORITIES:
            raise StoreError("INVALID_DEMAND_PRIORITY")
        if intent not in DEMAND_INTENTS:
            raise StoreError("INVALID_DEMAND_INTENT")
        uid = _check_ref(target_stable_uid, "INVALID_TARGET_STABLE_UID")
        clean_label = str(stakeholder_label or "").strip()[:80]
        clean_summary = str(summary or "").strip()[:240]
        if not clean_label or not clean_summary:
            raise StoreError("DEMAND_LABEL_AND_SUMMARY_REQUIRED")
        ev = _check_ref(evidence_ref, "INVALID_EVIDENCE_REF") if evidence_ref else None

        did = f"dem_{uuid4().hex[:10]}"
        now = _now_iso()
        with _DB_LOCK:
            with closing(duckdb.connect(str(_db_path(self.folder)), config=_DB_CONFIG)) as db:
                _init_s5_tables(db)
                db.execute(
                    """
                    INSERT INTO negotiation_demands(
                        project_id, demand_id, stakeholder_group, stakeholder_label,
                        target_stable_uid, priority, intent, summary, evidence_ref, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [self.project_id, did, stakeholder_group, clean_label, uid, priority, intent, clean_summary, ev, now],
                )
        return {
            "demand_id": did,
            "stakeholder_group": stakeholder_group,
            "stakeholder_label": clean_label,
            "target_stable_uid": uid,
            "priority": priority,
            "intent": intent,
            "summary": clean_summary,
            "evidence_ref": ev,
            "created_at": now,
        }

    def list_demands(self) -> list[dict[str, Any]]:
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return []
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_s5_tables(db)
                rows = db.execute(
                    """
                    SELECT demand_id, stakeholder_group, stakeholder_label, target_stable_uid,
                           priority, intent, summary, evidence_ref, created_at
                    FROM negotiation_demands
                    WHERE project_id = ?
                    ORDER BY created_at ASC, demand_id ASC
                    """,
                    [self.project_id],
                ).fetchall()
                return [
                    {
                        "demand_id": r[0],
                        "stakeholder_group": r[1],
                        "stakeholder_label": r[2],
                        "target_stable_uid": r[3],
                        "priority": r[4],
                        "intent": r[5],
                        "summary": r[6],
                        "evidence_ref": r[7],
                        "created_at": r[8],
                    }
                    for r in rows
                ]

    def save_round(
        self,
        *,
        title: str,
        origin: str,
        result: dict[str, Any],
        register_tree: bool = True,
        boundary_revision: str | None = None,
        project_version: int | None = None,
    ) -> dict[str, Any]:
        rid = f"neg_{uuid4().hex[:10]}"
        now = _now_iso()
        with _DB_LOCK:
            with closing(duckdb.connect(str(_db_path(self.folder)), config=_DB_CONFIG)) as db:
                _init_s5_tables(db)
                cnt_row = db.execute(
                    "SELECT COALESCE(MAX(round_no), 0) FROM negotiation_rounds WHERE project_id = ?",
                    [self.project_id],
                ).fetchone()
                round_no = int(cnt_row[0] or 0) + 1
                tree_node_id = None
                if register_tree:
                    va_m = (result.get("variant_a") or {}).get("summary") or {}
                    vb_m = (result.get("variant_b") or {}).get("summary") or {}
                    node = ProposalTreeStore(self.folder, self.project_id).register_node(
                        skill_id="negotiation",
                        run_ref=rid,
                        title=f"第 {round_no} 轮协商 · {title}"[:120],
                        branch_label=f"negotiation-r{round_no}",
                        snapshot_digest=digest([self.project_id, rid, va_m, vb_m]),
                        boundary_revision=boundary_revision,
                        project_version=project_version,
                        origin=origin if origin in ("human", "ai", "ai_edited") else "human",
                        status="saved",
                        metrics={"round_no": round_no, "a_satisfaction_pct": va_m.get("satisfaction_rate_pct"), "b_satisfaction_pct": vb_m.get("satisfaction_rate_pct")},
                        payload={"round_id": rid, "round_no": round_no},
                    )
                    tree_node_id = node["node_id"]
                db.execute(
                    """
                    INSERT INTO negotiation_rounds(
                        project_id, round_id, round_no, title, origin, result_json, tree_node_id, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [self.project_id, rid, round_no, str(title or "多方协商轮次")[:120], origin, _encode(result), tree_node_id, now],
                )
        return {"round_id": rid, "round_no": round_no, "tree_node_id": tree_node_id, "created_at": now}

    def list_rounds(self, limit: int = 20) -> list[dict[str, Any]]:
        cap = max(1, min(100, int(limit)))
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return []
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_s5_tables(db)
                rows = db.execute(
                    """
                    SELECT round_id, round_no, title, origin, result_json, tree_node_id, created_at
                    FROM negotiation_rounds
                    WHERE project_id = ?
                    ORDER BY round_no DESC
                    LIMIT ?
                    """,
                    [self.project_id, cap],
                ).fetchall()
                return [
                    {
                        "round_id": r[0],
                        "round_no": int(r[1]),
                        "title": r[2],
                        "origin": r[3],
                        "result": json.loads(r[4]),
                        "tree_node_id": r[5],
                        "created_at": r[6],
                    }
                    for r in rows
                ]


def _evaluate_single_variant_matrix(demands: list[dict[str, Any]], actions: list[dict[str, Any]]) -> dict[str, Any]:
    """Deterministically build bidirectional traceability matrix for one proposal variant."""
    norm_actions: list[dict[str, Any]] = []
    for idx, raw in enumerate(actions or [], 1):
        uid = str(raw.get("target_stable_uid") or raw.get("feature_ref") or "").strip()
        if not uid:
            continue
        aref = str(raw.get("action_ref") or f"act_{idx}").strip()
        norm_actions.append({
            "action_ref": aref,
            "target_stable_uid": uid,
            "op": str(raw.get("op") or "repair").strip().lower(),
            "summary": str(raw.get("summary") or raw.get("op") or "").strip()[:160],
            "origin": str(raw.get("origin") or "human"),
        })

    demand_rows: list[dict[str, Any]] = []
    act_addresses: dict[str, list[str]] = {a["action_ref"]: [] for a in norm_actions}
    act_conflicts: dict[str, list[str]] = {a["action_ref"]: [] for a in norm_actions}

    addressed_cnt = 0
    conflict_cnt = 0
    unaddressed_cnt = 0
    must_conflict_cnt = 0

    for d in demands:
        did = d["demand_id"]
        uid = d["target_stable_uid"]
        intent = d["intent"]
        group = d["stakeholder_group"]
        same_target = [a for a in norm_actions if a["target_stable_uid"] == uid]

        matched_ok: list[str] = []
        matched_bad: list[str] = []
        reasons: list[str] = []

        for a in same_target:
            op = a["op"]
            is_bad = op in _CONFLICT_OPS.get(intent, set()) or (group == "heritage_expert" and op in ("discuss_removal", "demolish"))
            is_good = op in _ADDRESS_OPS.get(intent, set())
            if is_bad:
                matched_bad.append(a["action_ref"])
                act_conflicts[a["action_ref"]].append(did)
                reasons.append(f"动作 {a['action_ref']}({op}) 与 {d['stakeholder_label']} 的 {intent} 诉求冲突")
            elif is_good:
                matched_ok.append(a["action_ref"])
                act_addresses[a["action_ref"]].append(did)

        if matched_bad:
            st = "conflict"
            conflict_cnt += 1
            if d["priority"] == "must":
                must_conflict_cnt += 1
        elif matched_ok:
            st = "addressed"
            addressed_cnt += 1
        else:
            st = "unaddressed"
            unaddressed_cnt += 1

        demand_rows.append({
            "demand_id": did,
            "stakeholder_group": group,
            "stakeholder_label": d["stakeholder_label"],
            "target_stable_uid": uid,
            "priority": d["priority"],
            "intent": intent,
            "status": st,
            "matched_action_refs": matched_ok,
            "conflicting_action_refs": matched_bad,
            "conflict_reason": "；".join(reasons) if reasons else None,
        })

    action_rows = [
        {
            **a,
            "addresses_demand_ids": act_addresses[a["action_ref"]],
            "conflicts_demand_ids": act_conflicts[a["action_ref"]],
        }
        for a in norm_actions
    ]

    total_d = len(demands)
    sat_pct = round(addressed_cnt / total_d * 100.0, 2) if total_d > 0 else None
    return {
        "status": "insufficient_data" if total_d == 0 else ("blocked" if must_conflict_cnt > 0 else "ok"),
        "summary": {
            "total_demands": total_d,
            "addressed_count": addressed_cnt,
            "conflict_count": conflict_cnt,
            "must_conflict_count": must_conflict_cnt,
            "unaddressed_count": unaddressed_cnt,
            "satisfaction_rate_pct": sat_pct,
        },
        "demand_to_actions": demand_rows,
        "action_to_demands": action_rows,
    }


def evaluate_negotiation_round(
    demands: list[dict[str, Any]],
    variant_a_actions: list[dict[str, Any]],
    variant_b_actions: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compare Variant A vs Variant B bidirectional stakeholder traceability matrices."""
    va = _evaluate_single_variant_matrix(demands, variant_a_actions)
    vb = _evaluate_single_variant_matrix(demands, variant_b_actions)
    return {
        "status": "insufficient_data" if not demands else "ok",
        "skill_id": "negotiation",
        "operator_rev": S5_NEGOTIATION_REV,
        "demand_count": len(demands),
        "variant_a": va,
        "variant_b": vb,
        "disclaimer": LEGAL_DISCLAIMER,
    }


def mediate_negotiation_with_deepseek(
    round_result: dict[str, Any],
    *,
    opt_in: bool = False,
    public_data: bool = False,
) -> dict[str, Any]:
    """Aliased, cost-capped DeepSeek qualitative mediation commentary (0 fabricated demand/action refs or numbers)."""
    if opt_in is not True or public_data is not True:
        raise ContractError("OUTBOUND_CONSENT_REQUIRED")
    host, model, key = _deepseek_profile()
    from src.utils.provider_usage import parse_provider_usage

    va = round_result.get("variant_a") or {}
    vb = round_result.get("variant_b") or {}
    d_alias_to_real: dict[str, str] = {}
    a_alias_to_real: dict[str, str] = {}
    demands_wire: list[dict[str, Any]] = []
    for idx, d in enumerate((va.get("demand_to_actions") or [])[:15], 1):
        alias = f"dem_{idx}"
        d_alias_to_real[alias] = d["demand_id"]
        vb_match = next((x for x in (vb.get("demand_to_actions") or []) if x["demand_id"] == d["demand_id"]), {})
        demands_wire.append({
            "demand_id": alias,
            "group": d["stakeholder_group"],
            "priority": d["priority"],
            "intent": d["intent"],
            "status_a": d["status"],
            "status_b": vb_match.get("status", "unaddressed"),
        })
    all_acts = list(va.get("action_to_demands") or []) + list(vb.get("action_to_demands") or [])
    seen_act: set[str] = set()
    acts_wire: list[dict[str, Any]] = []
    for a in all_acts[:20]:
        real_ref = a["action_ref"]
        if real_ref in seen_act:
            continue
        seen_act.add(real_ref)
        alias = f"act_{len(acts_wire) + 1}"
        a_alias_to_real[alias] = real_ref
        acts_wire.append({"action_ref": alias, "op": a["op"], "has_conflict": bool(a.get("conflicts_demand_ids"))})

    wire_payload = {
        "allowed_demand_ids": sorted(d_alias_to_real.keys()),
        "allowed_action_refs": sorted(a_alias_to_real.keys()),
        "demands": demands_wire,
        "actions": acts_wire,
    }
    req_body = {
        "model": model,
        "stream": False,
        "temperature": 0,
        "max_tokens": 260,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": _DEEPSEEK_S5_SYSTEM},
            {"role": "user", "content": canonical(wire_payload)},
        ],
    }
    conn = http.client.HTTPSConnection(host, 443, timeout=45)
    try:
        conn.request(
            "POST",
            _DEEPSEEK_PATH,
            canonical(req_body).encode("utf-8"),
            {"Authorization": "Bearer " + key, "Content-Type": "application/json", "Accept": "application/json"},
        )
        resp = conn.getresponse()
        if resp.status != 200:
            code = {401: "DEEPSEEK_AUTH_ERROR", 403: "DEEPSEEK_AUTH_ERROR", 402: "DEEPSEEK_BALANCE_LOW", 429: "DEEPSEEK_RATE_LIMITED"}
            raise ContractError(code.get(resp.status, "DEEPSEEK_UNAVAILABLE"))
        body = strict_json(resp.read(MAX_REPLY_BYTES + 1).decode("utf-8"))
    finally:
        conn.close()

    choices = body.get("choices")
    if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
        raise ContractError("DEEPSEEK_INVALID_REPLY")
    content = (choices[0].get("message") or {}).get("content")
    if not isinstance(content, str):
        raise ContractError("DEEPSEEK_INVALID_REPLY")
    parsed = strict_json(content)
    usage = parse_provider_usage(body)
    filtered = verify_and_filter_commentary(
        parsed,
        allowed_refs=set(d_alias_to_real.keys()),
        allowed_clauses=set(a_alias_to_real.keys()),
        ref_field="cited_demand_ids",
    )
    return {
        "model": model,
        "summary": filtered["summary"],
        "cited_demand_ids": [d_alias_to_real[x] for x in filtered["cited_demand_ids"]],
        "cited_action_refs": [a_alias_to_real[x] for x in filtered["cited_clause_ids"]],
        "audit": filtered["audit"],
        "disclaimer": LEGAL_DISCLAIMER,
        "usage": {
            "input_tokens": usage.input_tokens,
            "output_tokens": usage.output_tokens,
            "cache_read_tokens": usage.cache_read_tokens,
            "total_tokens": usage.total_tokens,
        } if usage else None,
    }
