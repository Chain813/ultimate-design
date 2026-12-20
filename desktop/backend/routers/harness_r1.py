"""R1 desktop planning: separate, versioned scenarios; never mutate source GIS."""
from __future__ import annotations

from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from contextvars import copy_context
from datetime import date
from hashlib import sha256
import json
from threading import Event, Lock
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from desktop.backend.deps import verify_session_token

router = APIRouter(prefix="/api/v1/harness-r1", tags=["harness-r1"],
                   dependencies=[Depends(verify_session_token)])
RULE_SET = "neighborhood_walk_15_v1"
LIMIT_BYTES = 24 * 1024 * 1024
MAX_JOBS = 16
PROFILE = {"time": "09:00", "speed_mps": 1, "minutes": 15, "user_group": "pedestrian"}
SURVEY_KEYS = frozenset(("profile", "walk_network", "origins", "facilities", "candidates", "locked", "source_manifest"))


class StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class SurveyRequest(StrictBody):
    project_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,96}$")
    project_version: int = Field(ge=0)
    boundary_revision: str = Field(pattern=r"^[0-9a-f]{32}$")
    survey: dict | None = None
    survey_confirmed: StrictBool = False


class Start(SurveyRequest):
    goal: str = Field(min_length=1, max_length=600)
    mode: Literal["local_rules", "configured_local", "configured_remote"]
    local_model_confirmed: StrictBool = False
    remote_model_confirmed: StrictBool = False
    public_data_confirmed: StrictBool = False


class Mutation(StrictBody):
    project_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,96}$")
    expected_revision: int = Field(ge=1)
    request_id: str = Field(pattern=r"^[A-Za-z0-9_-]{8,96}$")


class GeometryEdit(StrictBody):
    feature_ref: str = Field(min_length=1, max_length=128)
    geometry: dict


class Edit(Mutation):
    variant: Literal["A", "B"]
    edits: list[GeometryEdit] = Field(min_length=1, max_length=3)


class Adopt(Mutation):
    variant: Literal["A", "B"]
    human_confirmed: StrictBool


def _bad(code: str):
    return HTTPException(422, detail=code)


def _encode(item):
    return json.dumps(item, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")


def _fingerprint(item):
    return sha256(_encode(item)).hexdigest()


def _survey_scope(body, boundary):
    """Bind authoritative geometry and only accept auditable local observations."""
    source = body.survey
    if source is not None and not body.survey_confirmed:
        raise _bad("SURVEY_CONFIRMATION_REQUIRED")
    source = source or {}
    if source.keys() - SURVEY_KEYS:
        raise _bad("UNSUPPORTED_SURVEY_FIELDS")
    try:
        if len(_encode(source)) > LIMIT_BYTES:
            raise HTTPException(413, detail="SURVEY_BYTES_LIMIT")
    except (ValueError, TypeError, RecursionError):
        raise _bad("INVALID_SURVEY_JSON") from None
    sources = source.get("source_manifest", [])
    if not isinstance(sources, list) or len(sources) > 1000:
        raise _bad("INVALID_SOURCE_MANIFEST")
    refs = set()
    for entry in sources:
        if not isinstance(entry, dict) or set(entry) != {"ref", "label", "date"}:
            raise _bad("INVALID_SOURCE_MANIFEST")
        ref, label, stamp = entry["ref"], entry["label"], entry["date"]
        if (not isinstance(ref, str) or not 1 <= len(ref) <= 100 or ref in refs
                or not isinstance(label, str) or not 1 <= len(label.strip()) <= 120
                or not isinstance(stamp, str) or len(stamp) != 10):
            raise _bad("INVALID_SOURCE_MANIFEST")
        try:
            date.fromisoformat(stamp)
        except ValueError:
            raise _bad("INVALID_SOURCE_DATE") from None
        refs.add(ref)
    profile = source.get("profile", PROFILE)
    if (not isinstance(profile, dict) or profile.keys() - PROFILE.keys() or profile.get("minutes") != 15
            or profile.get("user_group") != "pedestrian" or not isinstance(profile.get("time"), str)
            or type(profile.get("speed_mps")) not in (int, float) or not .4 <= profile["speed_mps"] <= 2):
        raise _bad("INVALID_WALK_PROFILE")
    network = source.get("walk_network", {})
    if not isinstance(network, dict) or network.keys() - {"nodes", "edges", "barriers"}:
        raise _bad("INVALID_WALK_NETWORK")
    network = {k: network.get(k, []) for k in ("nodes", "edges", "barriers")}
    lists = {k: source.get(k, []) for k in ("origins", "facilities", "candidates", "locked")}
    semantic_lists = [lists[k] for k in ("origins", "facilities", "candidates")] + [network["edges"]]
    if any(not isinstance(x, list) or len(x) > 60000 for x in [*lists.values(), *network.values()]):
        raise _bad("INVALID_SURVEY_LIST")
    for items in semantic_lists:
        for item in items:
            if not isinstance(item, dict):
                raise _bad("INVALID_SURVEY_OBJECT")
            e = item.get("evidence_refs", [])
            if (not isinstance(e, list) or any(not isinstance(v, str) or v not in refs for v in e)
                    or (not e and (items is not network["edges"] or item.get("access_status") == "verified"))):
                raise _bad("SURVEY_SOURCE_MISSING")
    return {
        "crs": "EPSG:4326", "boundary": boundary, "source_manifest": sources, "profile": profile,
        "scope_ref": "scope_" + _fingerprint([body.project_id, body.project_version, body.boundary_revision, source])[:24],
        "walk_network": network, **lists,
    }


@contextmanager
def _project(project_id):
    from desktop.backend.harness_r0.scope import active_project
    from desktop.backend.project_layer_settings import LayerConflict, _active_dir

    engine, pid, folder = active_project(project_id)
    try:
        with engine._get_project_lock(pid), engine._lock:
            _active_dir(engine, pid)
            yield engine, folder
    except (LayerConflict, OSError, ValueError, KeyError):
        raise HTTPException(409, detail="PROJECT_CHANGED") from None


def _assert_reference(engine, project_id, version, revision):
    current = engine.get_project_viewport(project_id)
    if (engine.get_project_version(project_id) != version or current.get("fit_source") != "boundary"
            or current.get("fit_revision") != revision):
        raise HTTPException(409, detail="STALE_PROJECT_BOUNDARY")


# Stable, source-only tables, not rendered tiles, syntax caches, workspace mtime or
# the process-local version counter. Include geometry, CRS/schema and physical attributes.
_SOURCE_TABLES = ("boundary", "buildings", "plots", "roads", "poi", "landuse", "water", "rails")
_SOURCE_META_KEYS = tuple("layer_source_" + name for name in _SOURCE_TABLES)


def _project_input_digest(engine, project_id):
    stamps = []
    with closing(engine._connections[project_id].cursor()) as db:
        for name in _SOURCE_TABLES:
            # These SQL identifiers are hardcoded, never taken from an uploaded survey.
            schema = db.execute("""
                SELECT column_name, data_type FROM information_schema.columns
                WHERE table_catalog=current_database() AND table_schema='main' AND table_name=?
                ORDER BY ordinal_position
            """, [name]).fetchall()
            if not schema:
                stamps.append([name, None])
                continue
            if not any(row[0] == "geom" and row[1].startswith("GEOMETRY") for row in schema):
                raise HTTPException(409, detail="SOURCE_GEOMETRY_CHANGED")
            digest, size = db.execute(f"""
                SELECT sha256(coalesce(string_agg(fingerprint, '' ORDER BY fingerprint), '')), count(*)
                FROM (
                    SELECT sha256(to_json(the_row)) AS fingerprint
                    FROM (SELECT * EXCLUDE (geom), hex(ST_AsWKB(geom)) AS r1_geom_bytes FROM main."{name}") the_row
                )
            """).fetchone()
            stamps.append([name, schema, digest, size])
        meta = db.execute("""
            SELECT key, payload_json FROM main.stage_bus
            WHERE stage_code='00' AND key IN (SELECT unnest(?)) ORDER BY key
        """, [list(_SOURCE_META_KEYS)]).fetchall()
    return _fingerprint([stamps, meta])


def _assert_archive(engine, project_id, record):
    stamp, scope = record.get("stamp", {}), record.get("scope")
    current = engine.get_project_viewport(project_id)
    if (stamp.get("project_id") != project_id or stamp.get("rule_set_id") != RULE_SET
            or current.get("fit_source") != "boundary" or current.get("fit_revision") != stamp.get("boundary_revision")
            or not scope or _fingerprint(scope) != stamp.get("input_digest")
            or not stamp.get("project_input_digest")
            or _project_input_digest(engine, project_id) != stamp["project_input_digest"]):
        raise HTTPException(409, detail="STALE_PERSISTED_INPUTS")

def _prepare(body):
    from desktop.backend.boundary_export import _snapshot, _decode
    from shapely import force_2d, union_all
    from shapely.geometry import mapping

    with _project(body.project_id) as (engine, folder):
        _assert_reference(engine, body.project_id, body.project_version, body.boundary_revision)
        rows = _snapshot(engine, body.project_id, body.boundary_revision)
        with closing(engine._connections[body.project_id].cursor()) as db:
            found = db.execute("SELECT payload_json FROM main.stage_bus WHERE stage_code='00' AND key='layer_source_boundary'").fetchone()
            declared = json.loads(found[0]) if found else None
            if (not isinstance(declared, dict) or declared.get("origin") != "explicit_import"
                    or declared.get("revision") != body.boundary_revision or declared.get("count") != len(rows)):
                raise _bad("CONFIRMED_BOUNDARY_REQUIRED")
            # Inventory shows project layers as context, not field-verified walk links.
            context = {}
            for name in ("buildings", "plots", "roads", "poi", "landuse"):
                if engine._table_exists(db, name):
                    context[name] = db.execute(f"SELECT count(*) FROM main.{name}").fetchone()[0]
        shape = force_2d(union_all(_decode(rows)))
        if shape.is_empty or not shape.is_valid:
            raise _bad("INVALID_PROJECT_BOUNDARY")
        source = _survey_scope(body, mapping(shape))
        stamp = {"project_id": body.project_id, "project_version": body.project_version,
                 "boundary_revision": body.boundary_revision, "input_digest": _fingerprint(source),
                 "project_input_digest": _project_input_digest(engine, body.project_id),
                 "rule_set_id": RULE_SET}
        return source, stamp, context, folder


def _metric_view(value):
    """Survey-level samples stay local. Expose only calculations needed by the UI."""
    if isinstance(value, dict):
        return {k: _metric_view(v) for k, v in value.items() if k != "origins"}
    return value


def _public(result):
    return {k: _metric_view(v) if k == "comparability" else
            {name: variant | {"receipt": _metric_view(variant["receipt"])}
             for name, variant in v.items()} if k == "variants" else v
            for k, v in result.items() if k != "scope"}


def _store(folder, project_id):
    from desktop.backend.harness_r1.scenarios import ScenarioStore
    return ScenarioStore(folder, project_id)


def _handle_store(call):
    from desktop.backend.harness_r1.scenarios import ScenarioError
    try:
        return call()
    except ScenarioError as err:
        raise HTTPException(err.status_code, detail=err.code) from None


def _recompute(scope, collections):
    from desktop.backend.harness_r1.gis_tools import compare, evaluate
    receipts = {k: {"features": fc, "receipt": evaluate(scope, fc)}
                for k, fc in collections.items()}
    for item in receipts.values():
        rec = item["receipt"]
        if rec.get("status") != "ok":
            raise _bad(str(rec.get("reason_code", "SPATIAL_CHECK_FAILED")))
    verification = compare(scope, collections)
    if not verification.get("comparable"):
        raise _bad(str(verification.get("reason_code", "PAIR_NOT_COMPARABLE")))
    return receipts, verification


def _is_ok(response):
    return response.get("status") == "ok"


@router.get("/capabilities")
def capabilities():
    from desktop.backend.harness_r1.runner import DeepSeekR1Provider, LocalOllamaProvider
    return {"rule_set_id": RULE_SET, "max_survey_bytes": LIMIT_BYTES,
            "local_model": LocalOllamaProvider.readiness(),
            "remote_model": DeepSeekR1Provider.readiness()}


@router.post("/survey")
def survey(body: SurveyRequest):
    from desktop.backend.harness_r1.gis_tools import inventory
    scope, stamp, context, _ = _prepare(body)
    return {"stamp": stamp, "inventory": inventory(scope), "project_context_counts": context}


class _Job:
    def __init__(self, body):
        self.project_id = body.project_id
        self.id = "r1_" + uuid4().hex
        self.cancel = Event()
        self.state = {"run_id": self.id, "status": "running", "events": []}


_jobs = OrderedDict()
_lock = Lock()
_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="harness-r1")


def _job(run_id, project_id):
    with _lock:
        item = _jobs.get(run_id)
        if item is None or item.project_id != project_id:
            raise HTTPException(404, detail="RUN_NOT_FOUND")
        return item


def _run(job, body, scope, stamp, folder):
    from desktop.backend.harness_r1 import gis_tools as gis
    from desktop.backend.harness_r1.runner import (
        DeepSeekR1Provider, DeterministicProvider, Limits, LocalOllamaProvider, run_task,
    )
    staged = {}

    def current_stamp():
        try:
            with _project(body.project_id) as (engine, _):
                _assert_reference(engine, body.project_id, body.project_version, body.boundary_revision)
                return stamp
        except HTTPException:
            return {}

    def event(item):
        with _lock:
            job.state["events"].append(item)

    def stage(args):
        key = args["variant"]
        staged.pop(key, None)
        try:
            features = gis.materialize(scope, args["candidate_ref"])
        except ValueError as err:
            return {"status": "blocked", "reason_code": str(err)}
        result = gis.evaluate(scope, features)
        if _is_ok(result):
            staged[key] = features
        return {"status": result.get("status"), "reason_code": result.get("reason_code"),
                "candidate_ref": args["candidate_ref"], "variant": key, "feature_count": len(features["features"])}

    try:
        if body.mode == "local_rules":
            provider = DeterministicProvider()
            limits = Limits()
        elif body.mode == "configured_remote":
            provider = DeepSeekR1Provider.from_settings(
                opt_in=body.remote_model_confirmed,
                public_data=body.public_data_confirmed,
            )
            limits = Limits(max_steps=20, max_requests=12, max_items=4096, max_repairs=2, timeout_seconds=180)
        else:
            provider = LocalOllamaProvider.from_settings(local_opt_in=body.local_model_confirmed)
            limits = Limits()
        services = {
            "inventory": lambda _: gis.inventory(scope),
            "evidence_page": lambda a: gis.evidence_page(scope, **a),
            "stage_candidate": stage,
            "evaluate": lambda a: gis.evaluate(scope, staged[a["variant"]]),
            "compare": lambda _: gis.compare(scope, staged),
        }
        report = run_task(snapshot=stamp, provider=provider, services=services, current_snapshot=current_stamp,
                          cancelled=job.cancel.is_set, goal=body.goal, limits=limits, on_event=event)
        if _is_ok(report):
            # Commit a pair only after final authoritative validation and stale check.
            with _project(body.project_id) as (engine, _):
                _assert_reference(engine, body.project_id, body.project_version, body.boundary_revision)
                if _project_input_digest(engine, body.project_id) != stamp["project_input_digest"]:
                    raise HTTPException(409, detail="STALE_PERSISTED_INPUTS")
                variants, comparison = _recompute(scope, staged)
                if (not comparison.get("comparable") or set(variants) != {"A", "B"}
                        or not all(_is_ok(v["receipt"]) for v in variants.values())):
                    report = report | {"status": "blocked", "reason_code": "PAIR_NOT_COMPARABLE"}
                elif job.cancel.is_set():
                    report = report | {"status": "cancelled", "reason_code": "RUN_CANCELLED"}
                else:
                    trace_doc = {"mode": report.get("mode"), "model": report.get("model"),
                                 "events": report.get("events", []), "goal": body.goal}
                    if report.get("usage_totals"):
                        trace_doc["usage_totals"] = report["usage_totals"]
                    if report.get("provider_usage"):
                        trace_doc["provider_usage"] = report["provider_usage"]
                    record = _store(folder, body.project_id).save_pair(
                        run_id=job.id, stamp=stamp, scope=scope, variants=variants, comparability=comparison,
                        trace=trace_doc,
                        request_id=job.id)
                    report = report | {"scenario": _public(record)}
        with _lock:
            job.state = {k: v for k, v in report.items() if k != "result"} | {"run_id": job.id}
    except HTTPException as err:
        with _lock:
            job.state |= {"status": "stale" if err.status_code == 409 else "blocked", "reason_code": err.detail}
    except Exception as err:
        with _lock:
            reason = (getattr(err, "code", None) or getattr(err, "reason_code", None)
                      or (str(err) if isinstance(err, ValueError) and str(err).isupper() else None))
            job.state |= {"status": "blocked", "reason_code": reason or "RUN_FAILED"}


@router.post("/runs", status_code=202)
def start(body: Start):
    if body.mode == "configured_local" and not body.local_model_confirmed:
        raise _bad("LOCAL_MODEL_CONFIRMATION_REQUIRED")
    if body.mode == "configured_remote" and not (body.remote_model_confirmed and body.public_data_confirmed):
        raise _bad("REMOTE_MODEL_CONFIRMATION_REQUIRED")
    scope, stamp, _, folder = _prepare(body)
    job = _Job(body)
    with _lock:
        if any(x.state["status"] == "running" for x in _jobs.values()):
            raise HTTPException(409, detail="ANOTHER_RUN_ACTIVE")
        _jobs[job.id] = job
        while len(_jobs) > MAX_JOBS:
            _jobs.popitem(last=False)
    context = copy_context()
    _pool.submit(context.run, _run, job, body, scope, stamp, folder)
    return {"run_id": job.id, "status": "running"}


@router.get("/runs")
def running_jobs(project_id: str):
    with _project(project_id), _lock:
        return {"items": [{"run_id": j.id, "status": j.state["status"]} for j in _jobs.values()
                          if j.project_id == project_id and j.state["status"] == "running"]}

@router.get("/runs/{run_id}")
def run_status(run_id: str, project_id: str):
    with _project(project_id):
        item = _job(run_id, project_id)
        with _lock:
            return {**item.state, "events": list(item.state.get("events", []))}


@router.post("/runs/{run_id}/cancel")
def cancel(run_id: str, project_id: str):
    with _project(project_id):
        item = _job(run_id, project_id)
        item.cancel.set()
    return {"run_id": run_id, "cancel_requested": True}


@router.get("/scenarios")
def scenarios(project_id: str):
    with _project(project_id) as (_, folder):
        return {"items": _handle_store(lambda: _store(folder, project_id).list())}


@router.get("/scenarios/{run_id}")
def scenario(run_id: str, project_id: str, revision: int | None = None):
    with _project(project_id) as (engine, folder):
        record = _handle_store(lambda: _store(folder, project_id).get(run_id, revision))
        try:
            _assert_archive(engine, project_id, record)
            stale = False
        except HTTPException:
            stale = True
        return _public(record) | {"stale": stale}


@router.get("/scenarios/{run_id}/history")
def history(run_id: str, project_id: str):
    with _project(project_id) as (_, folder):
        return {"items": _handle_store(lambda: _store(folder, project_id).history(run_id))}


def _mutate(run_id, body, operation):
    pid = body.project_id
    with _project(pid) as (engine, folder):
        store = _store(folder, pid)
        current = _handle_store(lambda: store.get(run_id))
        stamp = current["stamp"]
        _assert_archive(engine, pid, current)
        delta = body.model_dump(exclude={"project_id", "expected_revision", "request_id"})
        if operation != "adopt":
            delta["recompute"] = _recompute
        result = _handle_store(lambda: getattr(store, operation)(
            run_id=run_id, stamp=stamp, expected_revision=body.expected_revision, request_id=body.request_id, **delta))
        return _public(result)


@router.post("/scenarios/{run_id}/edit")
def edit(run_id: str, body: Edit):
    return _mutate(run_id, body, "edit")


@router.post("/scenarios/{run_id}/undo")
def undo(run_id: str, body: Mutation):
    return _mutate(run_id, body, "undo")


@router.post("/scenarios/{run_id}/adopt")
def adopt(run_id: str, body: Adopt):
    if not body.human_confirmed:
        raise _bad("HUMAN_DECISION_REQUIRED")
    return _mutate(run_id, body, "adopt")


@router.get("/scenarios/{run_id}/export/{format}")
def export(run_id: str, format: Literal["gpkg", "geojson"], project_id: str, revision: int | None = None):
    with _project(project_id) as (engine, folder):
        store = _store(folder, project_id)
        if revision is None:
            current = _handle_store(lambda: store.get(run_id))
            _assert_archive(engine, project_id, current)
        blob = _handle_store(lambda: store.export(run_id, revision, format))
    media = "application/geopackage+sqlite3" if format == "gpkg" else "application/geo+json"
    return Response(content=blob, media_type=media,
                    headers={"Content-Disposition": f'attachment; filename="scenario.{format}"'})