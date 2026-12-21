"""Local Harness R0 application entry point wired to existing desktop project/session."""
from __future__ import annotations

from collections import OrderedDict
from contextlib import closing
from dataclasses import dataclass, field
import json
from threading import Lock, RLock
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from desktop.backend.deps import verify_session_token
from desktop.backend.harness_r0 import s1, s2
from desktop.backend.harness_r0.provider import (
    ConfiguredProvider, DeepSeekProvider, RelayProvider, build_context, run_assistant,
)
from desktop.backend.harness_r0.contracts import digest, list_skills
from desktop.backend.harness_r0.exports import encode_export
from desktop.backend.harness_r0.field_data import with_field_data
from desktop.backend.harness_r0.kernel import Run
from desktop.backend.harness_r0.scope import active_project, load_scope, validate_scope
from desktop.backend.harness_sp1.store import _DB_CONFIG, _DB_LOCK
from desktop.backend.project_layer_settings import LayerConflict, _active_dir, _checked_file

router = APIRouter(prefix="/api/v1/harness-r0", tags=["harness-r0"],
                   dependencies=[Depends(verify_session_token)])

Skill = Literal["renewal_variants", "street_diagnosis"]
Mode = Literal["manual", "fixture", "configured_model"]
MAX_RUNS = 10


class StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Brief(StrictBody):
    goal: str = Field(min_length=1, max_length=600)


class Start(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    project_version: int | None = None
    boundary_revision: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    skill_id: Skill
    mode: Mode = "manual"
    confirm_brief: StrictBool
    brief: Brief
    site_data: dict[str, Any] | None = None
    provider_kind: Literal["local","relay","deepseek"] | None = None
    brief_intent: Literal["improve_walkability","preserve_existing","review_public_space"] = "improve_walkability"
    allow_remote_summary: StrictBool = False
    public_data_confirmed: StrictBool = False


class PreviewBody(StrictBody):
    proposal: dict[str, Any] | None = None


class CompositeBody(StrictBody):
    artifact_ref: str = Field(min_length=1, max_length=128)
    selected_action_refs: list[str] = Field(min_length=1, max_length=64)


class SaveBody(StrictBody):
    artifact_ref: str = Field(min_length=1, max_length=128)
    action_set_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    human_confirmed: StrictBool


class EvidenceBody(StrictBody):
    schema_version: Literal["planning.request.v1"]
    intent: Literal["request_evidence"]
    scope_ref: str
    feature_refs: list[str] = Field(min_length=1, max_length=3)
    evidence_kind: str = Field(min_length=1, max_length=40)
    purpose: str = Field(min_length=1, max_length=40)


@dataclass
class Session:
    request: Start
    scope: dict
    versions: dict
    run: Run
    preview: dict | None = None
    composite: dict | None = None
    saved: bool = False
    provider_mode: str | None = None
    provider: Any = None
    lock: RLock = field(default_factory=RLock)


_runs = OrderedDict()
_runs_lock = Lock()


def _catalog(scope):
    return [{**row["properties"], "geometry":row["geometry"]} for row in scope["features"]["features"]]


def _view(sess):
    r = sess.run
    return {**r.receipt(), "project_id":sess.request.project_id, "mode":sess.request.mode,
            "skill_id":sess.request.skill_id, "provider_mode":sess.provider_mode,
            "feature_catalog":_catalog(sess.scope), "boundary":sess.scope["boundary"],
            "preview":sess.preview, "composite":sess.composite, "saved":sess.saved,
            "synthetic":sess.request.mode == "fixture"}


def _session(run_ref):
    with _runs_lock:
        sess = _runs.get(run_ref)
    if sess is None:
        raise HTTPException(404, "此运行不在内存中。请打开从本项目保存的方案。")
    active_project(sess.request.project_id)
    return sess


def _fresh(sess):
    req = sess.request
    active_project(req.project_id)
    if req.mode == "fixture":
        return
    try:
        validate_scope(req.project_id, req.boundary_revision, req.project_version, req.skill_id,
                       sess.versions["input_digest"])
    except HTTPException:
        sess.run.check(req.project_id, {**sess.versions, "input_digest":"stale"})
        raise


def _db(folder):
    import duckdb

    path = _checked_file(folder / "harness-proposals.duckdb")
    _checked_file(folder / "harness-proposals.duckdb.wal")
    return duckdb.connect(str(path), config=_DB_CONFIG)


def _encode(value):
    return json.dumps(value, allow_nan=False, ensure_ascii=False,
                      sort_keys=True, separators=(",", ":"))


def _archived(rid=None):
    import duckdb

    eng, pid, folder = active_project()
    with eng._get_project_lock(pid), eng._lock:
        _active_dir(eng, pid)
        path = _checked_file(folder / "harness-proposals.duckdb")
        _checked_file(folder / "harness-proposals.duckdb.wal")
        if not path.is_file():
            return [] if rid is None else None
        with _DB_LOCK, closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
            has_tbl = db.execute(
                "SELECT 1 FROM information_schema.tables WHERE table_schema='main' AND table_name='harness_saved' LIMIT 1"
            ).fetchone()
            if not has_tbl:
                return [] if rid is None else None
            if rid is None:
                return [{"run_ref":r, "mode":m, "skill_id":s, "artifact_ref":a} for r,m,s,a in db.execute(
                    "SELECT run_ref,mode,skill_id,artifact_ref FROM harness_saved WHERE project_id=? "
                    "ORDER BY saved_at DESC LIMIT 50", [pid]).fetchall()]
            row = db.execute("SELECT payload FROM harness_saved WHERE project_id=? AND run_ref=?",
                             [pid, rid]).fetchone()
    return json.loads(row[0]) if row else None


def _record(sess, receipt):
    if sess.request.mode == "fixture":
        return
    eng, pid, folder = active_project(sess.request.project_id)
    with eng._get_project_lock(pid), eng._lock:
        _active_dir(eng, pid)
        _fresh(sess)
        saved = {**_view(sess), "saved":True, "archive_only":True,
                 "saved_artifact":receipt, "feature_catalog":[],
                 "preview":None, "project_version":sess.request.project_version,
                 "audit":sess.run.audit, "provider_usage":(sess.preview or {}).get("provider_usage",[]),
                 "boundary_revision":sess.request.boundary_revision,
                 "compare_alternatives": (sess.preview or {}).get("variants",[]),
                 "input_digest":sess.versions["input_digest"]}
        raw = _encode(saved)
        if len(raw.encode("utf-8")) > 8 * 1024 * 1024:
            raise HTTPException(413, "方案数据过大，未保存。")
        with _DB_LOCK, closing(_db(folder)) as db:
            db.execute("BEGIN TRANSACTION")
            try:
                db.execute("""CREATE TABLE IF NOT EXISTS harness_saved (
                    project_id VARCHAR, run_ref VARCHAR PRIMARY KEY,
                    mode VARCHAR, skill_id VARCHAR, artifact_ref VARCHAR, payload VARCHAR,
                    saved_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
                old = db.execute("SELECT artifact_ref FROM harness_saved WHERE run_ref=?",
                                 [sess.run.run_ref]).fetchone()
                if old is not None:
                    if old[0] != receipt["artifact_ref"]:
                        raise HTTPException(409, "此版本已保存。要采纳另一个版本，请另建运行。")
                else:
                    db.execute("INSERT INTO harness_saved(project_id,run_ref,mode,skill_id,artifact_ref,payload) VALUES (?,?,?,?,?,?)",
                               [pid,sess.run.run_ref,sess.request.mode,sess.request.skill_id,receipt["artifact_ref"],raw])
                db.execute("COMMIT")
            except Exception:
                db.execute("ROLLBACK")
                raise


@router.get("/skills")
def skills():
    local,relay,deepseek = _model_capabilities()
    kind = "local" if local else ("deepseek" if deepseek else ("relay" if relay else None))
    model_name = deepseek if kind=="deepseek" else (relay if kind=="relay" else None)
    return {"skills":list_skills(), "configured_model_available":kind is not None,
            "configured_model_kind":kind, "configured_model_name":model_name,
            "configured_model_options":[x for x,enabled in [("local",local),("deepseek",deepseek),("relay",relay)] if enabled],
            "requires_remote_consent":kind in ("relay","deepseek")}


@router.post("/runs")
def create_run(body:Start):
    if not body.confirm_brief or not body.brief.goal.strip():
        raise HTTPException(422, "需先确认有明确意图的任务书。")
    active_project(body.project_id)
    selected = None
    if body.mode == "configured_model":
        local,relay,deepseek = _model_capabilities()
        selected = body.provider_kind or ("local" if local else ("deepseek" if deepseek else ("relay" if relay else None)))
        if (body.skill_id != "renewal_variants" or selected is None
                or (selected=="local" and not local)
                or (selected=="relay" and not relay)
                or (selected=="deepseek" and not deepseek)):
            raise HTTPException(409, "未配置可用的模型通道，仍可使用手工模式。")
        if selected in ("relay","deepseek") and not (body.allow_remote_summary and body.public_data_confirmed):
            raise HTTPException(422, "仅确认属于公开数据的工程可由用户授权外发本次匿名摘要。")
    if body.mode == "fixture":
        scope = (s2.demo_scope() if body.skill_id == "street_diagnosis" and hasattr(s2,"demo_scope")
                 else s1.demo_scope())
    else:
        scope, _ = load_scope(body.project_id,body.boundary_revision,body.project_version,body.skill_id)
        if body.site_data is not None:
            if body.skill_id != "renewal_variants":
                raise HTTPException(422, "手工锚点文件只适用于拆改留。")
            scope = with_field_data(scope,body.site_data)
    catalog = _catalog(scope)
    net = scope.get("walk_network") or {}
    refs = sorted({ev for f in catalog for ev in f.get("evidence_refs",[])} |
                  {ev for edge in net.get("edges",[]) for ev in edge.get("evidence_refs",[])})
    versions = {"workspace_version":body.project_version, "boundary_revision":body.boundary_revision,
                "input_digest":scope.get("data_digest") or digest(scope),
                "ruleset_rev":"r0-1", "metrics_rev":"r0-1", "field_ref":scope.get("field_ref"), "scope_digest":digest(scope)}
    run = Run(body.skill_id, project_id=body.project_id, versions=versions, scope_ref=scope["scope_ref"],
              feature_refs=[f["feature_ref"] for f in catalog], evidence=scope.get("evidence",{}),
              evidence_refs=refs, can_preview=True, can_save=True)
    sess = Session(body,scope,versions,run)
    if selected is not None:
        from desktop.backend.harness_r0.contracts import ContractError
        try:
            sess.provider = (
                DeepSeekProvider.from_settings(run,opt_in=True,public_data=True)
                if selected=="deepseek"
                else (RelayProvider.from_settings(run,opt_in=True,public_data=True)
                      if selected=="relay"
                      else ConfiguredProvider.from_settings(local_opt_in=True))
            )
        except (ContractError,OSError,RuntimeError,TypeError,ValueError):
            raise HTTPException(409, "配置或授权已变化，请重新选择模型通道。") from None
    with _runs_lock:
        _runs[run.run_ref] = sess
        while len(_runs)>MAX_RUNS:
            del _runs[next(iter(_runs))]
    return _view(sess)


@router.get("/runs/saved")
def saved_runs():
    return {"items":_archived()}


def _read_result(run_ref):
    """Saved results always replay their own immutable geometry, including before restart."""
    try:
        sess = _session(run_ref)
    except HTTPException as exc:
        if exc.status_code != 404:
            raise
    else:
        with sess.lock:
            if not sess.saved or sess.request.mode == "fixture":
                _fresh(sess)
                return _view(sess)
    archived = _archived(run_ref)
    if archived is None:
        raise HTTPException(404, "未在当前工程中找到此任务的归档。")
    return {**archived, "saved_export_allowed": True}


@router.get("/runs/{run_ref}")
def view_run(run_ref:str):
    return _read_result(run_ref)


@router.post("/runs/{run_ref}/evidence")
def evidence(run_ref:str, body:EvidenceBody):
    sess = _session(run_ref)
    with sess.lock:
        _fresh(sess)
        return sess.run.inspect_evidence(body.model_dump())


@router.post("/runs/{run_ref}/cancel")
def cancel(run_ref:str):
    sess = _session(run_ref)
    sess.run.cancel()
    return {"run_ref":run_ref, "status":"ok", "reason_code":"CANCELLED"}


@router.post("/runs/{run_ref}/preview")
def preview(run_ref:str, body:PreviewBody):
    sess = _session(run_ref)
    with sess.lock:
        _fresh(sess)
        if sess.saved:
            raise HTTPException(409, "已保存的方案不可覆盖。")
        if sess.request.mode == "configured_model" and sess.request.skill_id == "renewal_variants":
            return _model_preview(sess)
        if sess.request.skill_id == "street_diagnosis":
            result = s2.run_diagnostic(sess.run,sess.scope)
            if result.get("status")=="ok":
                result = {**result,"action_set_sha256":digest(result),"actions":[],
                          "harness_output_kind":"diagnostic"}
            sess.preview, sess.composite = result,result
            return result
        proposal = body.proposal
        if proposal is None and sess.request.mode=="fixture":
            proposal = s1.demo_proposal()
        if proposal is None:
            return sess.run.receipt("insufficient_data", "PROPOSAL_REQUIRED")
        if len(_encode(proposal).encode("utf-8"))>64*1024:
            raise HTTPException(413, "方案参数超过 64 KiB。")
        args = {"origin":"human"}
        result = s1.preview_variants(sess.run,sess.scope,proposal,**args)
        _fresh(sess)
        sess.preview,sess.composite = result,None
        return result


@router.post("/runs/{run_ref}/composite")
def composite(run_ref:str,body:CompositeBody):
    sess = _session(run_ref)
    with sess.lock:
        _fresh(sess)
        if sess.saved or sess.request.skill_id != "renewal_variants" or not sess.preview or body.artifact_ref != sess.preview.get("artifact_ref"):
            raise HTTPException(409, "原预演已变更、归档或不支持组合。")
        result = s1.validate_composite(sess.run,sess.scope,body.selected_action_refs,preview=sess.preview)
        _fresh(sess)
        sess.composite = result
        return result


@router.post("/runs/{run_ref}/save")
def save(run_ref:str,body:SaveBody):
    sess = _session(run_ref)
    with sess.lock:
        _fresh(sess)
        receipt = sess.composite
        if (not receipt or receipt.get("status") != "ok" or body.artifact_ref != receipt.get("artifact_ref")
                or body.action_set_sha256 != receipt.get("action_set_sha256") or not body.human_confirmed):
            raise HTTPException(409, "仅可保存当前已校验、且用户明确确认的成果。")
        if not sess.saved:
            if sess.request.skill_id == "street_diagnosis":
                _record(sess,receipt)
            else:
                from desktop.backend.harness_r0.contracts import ContractError
                try:
                    sess.run.adopt_once(receipt.get("adoption_receipt"),receipt.get("actions", ()),
                        project_id=sess.request.project_id,versions=sess.versions,human_confirmed=True,
                        commit=lambda:_record(sess,receipt))
                except ContractError:
                    raise HTTPException(409, "组合回执已失效，请重新校验。") from None
            sess.saved=True
        return {**receipt,"saved":True, "archive_only":sess.request.mode != "fixture"}


@router.get("/runs/{run_ref}/exports/{format}")
def export(run_ref:str,format:Literal["gpkg","png","geojson"],artifact_ref:str|None=None):
    result = _read_result(run_ref)
    if not result["saved"]:
        raise HTTPException(409, "仅可导出经确认保存的版本。")
    receipt = result.get("saved_artifact") or result["composite"]
    variants = result.get("compare_alternatives") or (result.get("preview") or {}).get("variants", ())
    return _export_result(format, receipt, result["boundary"], result["mode"], artifact_ref, variants)


def _model_capabilities():
    try:
        local = ConfiguredProvider.is_configured()
        relay = RelayProvider.configured_model()
        deepseek = DeepSeekProvider.configured_model()
        return local, relay, deepseek
    except (OSError, RuntimeError, TypeError, ValueError):
        return False, None, None


def _model_preview(sess):
    provider=sess.provider
    if provider is None:
        return sess.run.receipt("blocked","PROVIDER_UNAVAILABLE")
    # Remote sees a closed task intent only. Never send free-text briefs, geometry, filenames or user notes.
    from desktop.backend.harness_r0.contracts import ContractError

    try:
        context = build_context(sess.run,features=sess.scope["features"]["features"],brief_intent=sess.request.brief_intent,
                                brief_goal=sess.request.brief.goal if provider.mode == "configured_local" else None)
        out = run_assistant(sess.run,context,provider,
                            preview=lambda prop:s1.preview_variants(sess.run,sess.scope,prop,origin="ai"),
                            check_cancelled=lambda:_fresh(sess))
    except ContractError as exc:
        # Invalid brief, revoked consent, or cancellation before dispatch.
        out = {"mode": provider.mode, "reason_code": exc.code, "request_count": sess.run.request_count}
    _fresh(sess)
    sess.provider_mode = out.get("mode")
    # Evidence lookup is an intermediate step. Its OK is never an A/B preview.
    receipt = out.get("preview")
    if not isinstance(receipt,dict):
        reason = out.get("reason_code")
        if not reason or reason == "OK":
            reason = "PROVIDER_OUTPUT_INVALID"
        receipt = sess.run.receipt("blocked",reason)
    result = {**receipt,"provider_mode":out.get("mode"),"request_count":out.get("request_count",0),
              "provider_reason_code":out.get("reason_code"),
              "provider_usage":[{"attempt":e["attempt"],"usage":e.get("usage"),
                                 "charged_yuan":e.get("charged_yuan")} for e in out.get("history",())]}
    sess.preview,sess.composite = result,None
    return result


def _export_result(format,receipt,boundary,mode,artifact_ref, alternatives=()):
    if artifact_ref is not None and artifact_ref != receipt.get("artifact_ref"):
        raise HTTPException(409, "请选择已保存的正确方案版本。")
    collections = {"D" if receipt.get("harness_output_kind")=="diagnostic" else "C":receipt["features"]}
    if format=="png":
        for w in alternatives:
            if w.get("status")=="ok" and w.get("variant") in ("A","B"):
                collections[w["variant"]] = w["features"]
    try:
        data, media, filename = encode_export(format,receipt,collections,boundary,mode)
    except (ValueError,KeyError,TypeError,ImportError,RuntimeError,OSError):
        raise HTTPException(422, "导出校验未通过，未生成可能丢失数据的成果。") from None
    return Response(data,media_type=media,headers={"Content-Disposition":f'attachment; filename="{filename}"',
                                                  "Cache-Control":"no-store"})
