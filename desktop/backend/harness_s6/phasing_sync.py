"""Stage 11 Phasing Ledger Reconciliation: side-by-side diff, preserve manual defaults, optimistic-locked 3-way commit."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import HTTPException

from desktop.backend.harness_s4.engine import MassingStudyStore
from desktop.backend.harness_sp1.store import ProposalTreeStore
from desktop.backend.routers.delivery_skills import (
    Stage11PhasingUpdateRequest,
    Stage11PlotEdit,
    _stage11_ledger,
)

STAGE11_BASE_URL = "#/delivery/phasing"


def _stage11_plot_url(pid_key: str) -> str:
    return f"{STAGE11_BASE_URL}?highlight_plot={pid_key}"


def _derive_harness_suggestions(folder: Path, project_id: str) -> dict[str, dict[str, Any]]:
    """Collect latest saved S4 massing / Proposal Tree suggestions keyed by plot_id (read-only from harness-proposals.duckdb).

    Respects `selected_variant` ("A" or "B"), skips any `blocked` or stale variant,
    and emits Stage 11-compatible `renewal_mode` strings matching `/^[留改拆](?:$|[（(])/`.
    """
    suggestions: dict[str, dict[str, Any]] = {}
    nodes = ProposalTreeStore(folder, project_id).list_nodes()
    node_by_id = {str(n["node_id"]): n for n in nodes}

    studies = MassingStudyStore(folder, project_id).list_studies(limit=20)
    for st in studies:
        pref = str(st.get("parcel_ref") or "")
        pid_key = pref[5:] if pref.startswith("plot_") else pref
        if not pid_key or pid_key in suggestions:
            continue

        comp = st.get("comparison") or {}
        linked_node = node_by_id.get(str(st.get("tree_node_id") or ""))
        if linked_node is not None and (
            linked_node.get("stale") or linked_node.get("status") in ("blocked", "stale_needs_recompute")
        ):
            continue

        sel_raw = (
            comp.get("selected_variant")
            or st.get("selected_variant")
            or ((linked_node.get("payload") or {}).get("selected_variant") if linked_node else None)
            or "A"
        )
        sel = "B" if str(sel_raw).strip().upper() == "B" else "A"
        chosen = comp.get("variant_b" if sel == "B" else "variant_a") or {}
        # Never suggest an empty or blocked massing variant for Stage 11 adoption!
        if not chosen or str(chosen.get("status") or "").strip().lower() == "blocked":
            continue

        metrics = chosen.get("metrics") or {}
        layout = (chosen.get("params") or {}).get("layout_type") or "courtyard"
        far = metrics.get("far")
        renewal_mode = "改（有机更新·局部加建）" if layout in ("courtyard", "row_bars") else "改（综合更新·节点提质）"
        suggestions[pid_key] = {
            "source_ref": st["study_id"],
            "source_skill": "massing_study",
            "selected_variant": sel,
            "origin": st.get("origin") or "human",
            "renewal_mode": renewal_mode,
            "phase": "近期实施（第 1–2 年）",
            "macro_role": f"S4体块方案{sel}({layout}) · FAR={far if far is not None else '未核实'}",
        }

    # Also inspect Proposal Tree for non-stale, non-blocked renewal_variants / neighborhood_15min saved nodes
    for n in nodes:
        if n.get("stale") or n.get("status") in ("stale_needs_recompute", "blocked"):
            continue
        payload = n.get("payload") or {}
        pref = str(payload.get("parcel_ref") or payload.get("plot_id") or "")
        pid_key = pref[5:] if pref.startswith("plot_") else pref
        if pid_key and pid_key not in suggestions:
            suggestions[pid_key] = {
                "source_ref": n["node_id"],
                "source_skill": n["skill_id"],
                "origin": n.get("origin") or "human",
                "renewal_mode": "留（微更新·公共空间织补）",
                "phase": "近期示范（第 1 年）",
                "macro_role": f"方案树已采纳({n['title']})",
            }
    return suggestions


def build_phasing_diff(project_id: str, folder: Path) -> dict[str, Any]:
    """Compare live Stage 11 phasing ledger values against Harness adopted suggestions without mutating Stage 11."""
    ledger = _stage11_ledger(project_id)
    suggestions = _derive_harness_suggestions(folder, project_id)
    plots = ledger.get("plots") or []

    rows: list[dict[str, Any]] = []
    for p in plots:
        pid_key = str(p["plot_id"])
        sug = suggestions.get(pid_key)
        current_vals = {
            "renewal_mode": p.get("renewal_mode") or "",
            "phase": p.get("phase") or "",
            "start_year": p.get("start_year"),
            "duration_years": p.get("duration_years"),
            "investment_wan": p.get("investment_wan"),
            "funding_source": p.get("funding_source") or "",
            "macro_role": p.get("macro_role") or "",
        }
        has_diff = False
        if sug:
            for k in ("renewal_mode", "phase", "macro_role"):
                if sug.get(k) and sug[k] != current_vals[k]:
                    has_diff = True
        rows.append({
            "plot_id": pid_key,
            "name": p["name"],
            "ledger_current": current_vals,
            "harness_suggestion": sug,
            "has_suggestion": sug is not None,
            "has_diff": has_diff,
            # Default strictly preserves existing manual values!
            "default_keep_manual": True,
            "stage11_jump_url": _stage11_plot_url(pid_key),
        })

    return {
        "status": "ok",
        "project_id": project_id,
        "target_plot_id": ledger.get("target_plot_id"),
        "revision": ledger.get("revision"),
        "editable": bool(ledger.get("editable", True)),
        "rows": rows,
        "suggested_count": sum(1 for r in rows if r["has_suggestion"]),
        "stage11_url": STAGE11_BASE_URL,
        "notice": "默认保留台账人工现值；仅勾选明确采纳的地块并通过三方确认与乐观锁校验后，才写入 Stage 11 正式台账。",
    }


def commit_phasing_sync(
    project_id: str,
    *,
    revision: str,
    target_plot_id: str | int | None,
    accepted_edits: list[dict[str, Any]],
    human_reviewed: bool,
    preserve_unselected_manual: bool,
    confirm_write_stage11: bool,
) -> dict[str, Any]:
    """Commit explicitly approved row edits to Stage 11 via `_stage11_ledger` with SHA-256 optimistic lock."""
    if not (human_reviewed and preserve_unselected_manual and confirm_write_stage11):
        raise HTTPException(422, "写入 Stage 11 台账前必须完成三方确认（人工核对、保留未选人工值、确认写入）。")
    if not accepted_edits:
        raise HTTPException(422, "请至少勾选 1 个需要同步到 Stage 11 台账的地块。")

    edits: list[Stage11PlotEdit] = []
    for raw in accepted_edits:
        cleaned = {k: v for k, v in raw.items() if k in {
            "plot_id", "name", "renewal_mode", "phase", "start_year",
            "duration_years", "investment_wan", "funding_source", "macro_role",
        }}
        edits.append(Stage11PlotEdit(**cleaned))

    req = Stage11PhasingUpdateRequest(
        project_id=project_id,
        target_plot_id=target_plot_id,
        revision=revision,
        plots=edits,
    )
    updated = _stage11_ledger(project_id, update=req)
    first_pid = str(edits[0].plot_id)
    return {
        "status": "ok",
        "project_id": project_id,
        "updated_plot_ids": [str(e.plot_id) for e in edits],
        "new_revision": updated.get("revision"),
        "stage11_jump_url": _stage11_plot_url(first_pid),
        "stage11_url": STAGE11_BASE_URL,
        "notice": f"已通过乐观锁安全同步 {len(edits)} 个地块至 Stage 11 分期台账，其余未勾选地块人工现值保持不变。",
    }
