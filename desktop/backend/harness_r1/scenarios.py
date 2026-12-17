"""Local, version-bound, immutable editable overlay pairs. Never writes workspace.duckdb.

The route holds the active project's lock and verifies the live source stamp; this
adapter owns optimistic revision checks, persistence and edit coupling. Only the
trusted runner supplies scope/receipts. Neither HTTP clients nor models set metrics.
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from threading import RLock

import duckdb
from shapely.geometry import shape

from desktop.backend.project_layer_settings import _checked_file

_DB = "harness-scenarios-v1.duckdb"
_LOCK = RLock()
_CONFIG = {"enable_external_access": "false", "threads": "1"}
_KINDS = {"entrance": "Point", "walk_link": "LineString", "service_use": "Polygon"}
_STAMP = ("project_id", "project_version", "boundary_revision", "input_digest", "rule_set_id")


class ScenarioError(ValueError):
    def __init__(self, code, status_code=422):
        self.code = code
        self.status_code = status_code
        super().__init__(code)


def _json(value):
    try:
        return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    except (TypeError, ValueError, OverflowError) as exc:
        raise ScenarioError("NON_JSON_SCENARIO") from exc


def _copy(value):
    # Normalize tuple coordinates and reject NaN before both hashing and validation.
    return json.loads(_json(value))


def _digest(value):
    return sha256(_json(value).encode("utf-8")).hexdigest()


def _ref(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 256 or "\0" in value:
        raise ScenarioError("INVALID_REFERENCE")
    return value


def _geometry(kind, geom):
    expected = ("Polygon", "MultiPolygon") if kind == "service_use" else (_KINDS.get(kind),)
    if kind not in _KINDS or not isinstance(geom, dict) or geom.get("type") not in expected:
        raise ScenarioError("WRONG_GEOMETRY_KIND")
    if set(geom) != {"type", "coordinates"}:
        raise ScenarioError("INVALID_GEOMETRY")
    def _coordinates(coords, depth):
        if not isinstance(coords, list) or not coords:
            return False
        if not depth:
            return len(coords) == 2 and all(type(x) in (int, float) for x in coords)
        if depth == 1 and kind == "service_use" and coords[0] != coords[-1]:
            return False
        return all(_coordinates(p, depth - 1) for p in coords)
    depth = {"Point": 0, "LineString": 1, "Polygon": 2, "MultiPolygon": 3}[geom["type"]]
    if not _coordinates(geom.get("coordinates"), depth):
        raise ScenarioError("INVALID_COORDINATES")
    try:
        g = shape(geom)
        if (g.is_empty or not g.is_valid or g.has_z or getattr(g, "has_m", False)
                or not (-180 <= g.bounds[0] <= g.bounds[2] <= 180
                        and -90 <= g.bounds[1] <= g.bounds[3] <= 90)):
            raise ScenarioError("INVALID_GEOMETRY")
    except Exception as exc:
        raise ScenarioError("INVALID_GEOMETRY") from exc


def _features(fc):
    if not isinstance(fc, dict) or fc.get("type") != "FeatureCollection":
        raise ScenarioError("INVALID_COLLECTION")
    members = fc.get("features")
    if not isinstance(members, list) or len(members) != len(_KINDS):
        raise ScenarioError("INCOMPLETE_GEOMETRY")
    by_kind, ids, parents = {}, set(), set()
    for item in members:
        if not isinstance(item, dict) or item.get("type") != "Feature":
            raise ScenarioError("INVALID_FEATURE")
        props = item.get("properties")
        if not isinstance(props, dict):
            raise ScenarioError("INVALID_PROPERTIES")
        fid = _ref(item.get("id"))
        kind = _ref(props.get("kind"))
        if fid != props.get("feature_ref") or fid in ids or kind in by_kind:
            raise ScenarioError("INVALID_IDENTITY")
        ids.add(fid)
        parents.add(_ref(props.get("candidate_ref")))
        _ref(props.get("source_ref"))
        ev = props.get("evidence_refs")
        if not isinstance(ev, list) or not ev:
            raise ScenarioError("MISSING_EVIDENCE")
        for ref in ev:
            _ref(ref)
        _geometry(kind, item.get("geometry"))
        by_kind[kind] = item
    if len(parents) != 1:
        raise ScenarioError("MIXED_CANDIDATES")
    return by_kind


def _check_pair(variants, comparison):
    if not isinstance(variants, dict) or set(variants) != {"A", "B"}:
        raise ScenarioError("INCOMPLETE_PAIR")
    candidates = set()
    for variant in variants.values():
        if not isinstance(variant, dict):
            raise ScenarioError("INVALID_VARIANT")
        objects = _features(variant.get("features"))
        candidates.add(objects["entrance"]["properties"]["candidate_ref"])
        receipt = variant.get("receipt")
        if not isinstance(receipt, dict) or receipt.get("status") != "ok":
            raise ScenarioError("SPATIAL_CHECK_FAILED")
    if len(candidates) != 2:
        raise ScenarioError("DUPLICATE_CANDIDATE")
    if not isinstance(comparison, dict) or comparison.get("status") != "ok" or comparison.get("comparable") is not True:
        raise ScenarioError("INVALID_COMPARISON")


def _apply_edits(fc, edits):
    if not isinstance(edits, list) or not 1 <= len(edits) <= len(_KINDS):
        raise ScenarioError("INVALID_EDIT_SET")
    objects = _features(fc)
    index = {obj["id"]: obj for obj in objects.values()}
    changed = set()
    for change in edits:
        if not isinstance(change, dict) or set(change) != {"feature_ref", "geometry"}:
            raise ScenarioError("GEOMETRY_EDIT_ONLY")
        obj = index.get(_ref(change["feature_ref"]))
        if obj is None:
            raise ScenarioError("UNKNOWN_FEATURE")
        kind = obj["properties"]["kind"]
        if kind in changed:
            raise ScenarioError("DUPLICATE_EDIT")
        _geometry(kind, change["geometry"])
        obj["geometry"] = change["geometry"]
        changed.add(kind)
    gate = objects["entrance"]["geometry"]["coordinates"]
    path = objects["walk_link"]["geometry"]["coordinates"]
    if "entrance" in changed and "walk_link" not in changed:
        path[-1] = gate
    if path[-1] != gate and ("entrance" in changed or "walk_link" in changed):
        raise ScenarioError("GATE_LINK_DISCONNECTED")
    _features(fc)


def _summary(row):
    return {key: row[key] for key in (
        "run_id", "project_id", "stamp", "revision", "operation", "created_at", "adopted_variant",
        "digest", "parent_revision", "undo_revision",
    )}


class ScenarioStore:
    """Append-only, per-project pair snapshots. Immutable survey facts are stored once."""

    def __init__(self, folder, project_id):
        self.folder = Path(folder)
        self.project_id = _ref(project_id)

    def _path(self):
        path = _checked_file(self.folder / _DB)
        _checked_file(self.folder / (_DB + ".wal"))
        return path

    def _stamp(self, stamp):
        if not isinstance(stamp, dict) or stamp.get("project_id") != self.project_id:
            raise ScenarioError("PROJECT_CHANGED", 409)
        version = stamp.get("project_version")
        if type(version) is not int or version < 0:
            raise ScenarioError("INVALID_PROJECT_VERSION")
        for key in _STAMP:
            if key != "project_version":
                _ref(stamp.get(key))

    @staticmethod
    def _init(db):
        db.execute("""CREATE TABLE IF NOT EXISTS planning_runs (
            project_id VARCHAR NOT NULL, run_id VARCHAR NOT NULL, meta VARCHAR NOT NULL,
            PRIMARY KEY(project_id,run_id))""")
        db.execute("""CREATE TABLE IF NOT EXISTS planning_revisions (
            project_id VARCHAR NOT NULL, run_id VARCHAR NOT NULL, revision BIGINT NOT NULL,
            request_id VARCHAR NOT NULL, request_hash VARCHAR NOT NULL, summary VARCHAR NOT NULL,
            payload VARCHAR NOT NULL, created_at VARCHAR NOT NULL,
            PRIMARY KEY(project_id,run_id,revision), UNIQUE(project_id,run_id,request_id))""")

    def _row(self, db, rid, revision=None):
        where = "project_id=? AND run_id=?"
        args = [self.project_id, rid]
        if revision is not None:
            if type(revision) is not int or not 1 <= revision < 2**63:
                raise ScenarioError("INVALID_REVISION")
            where += " AND revision=?"
            args.append(revision)
        value = db.execute(
            "SELECT meta,payload,revision FROM planning_revisions "
            "JOIN planning_runs USING(project_id,run_id) WHERE " + where +
            " ORDER BY revision DESC LIMIT 1", args).fetchone()
        if value is None:
            return None
        row = {**json.loads(value[0]), **json.loads(value[1])}
        expected = row.pop("digest", None)
        if (row["project_id"] != self.project_id or row["run_id"] != rid
                or row["revision"] != value[2] or _digest(row) != expected):
            raise ScenarioError("DAMAGED_SCENARIO", 409)
        return {**row, "digest": expected}

    def get(self, run_id, revision=None):
        with _LOCK:
            path = self._path()
            if path.exists():
                with closing(duckdb.connect(str(path), read_only=True, config=_CONFIG)) as db:
                    result = self._row(db, _ref(run_id), revision)
                    if result is not None:
                        return result
        raise ScenarioError("SCENARIO_NOT_FOUND", 404)

    def _summaries(self, rid):
        with _LOCK:
            path = self._path()
            if not path.exists():
                return []
            with closing(duckdb.connect(str(path), read_only=True, config=_CONFIG)) as db:
                if rid is not None:
                    rows = db.execute("SELECT summary FROM planning_revisions WHERE project_id=? AND run_id=? "
                                      "ORDER BY revision DESC", [self.project_id, rid]).fetchall()
                else:
                    rows = db.execute("SELECT summary FROM planning_revisions WHERE project_id=? "
                                      "QUALIFY row_number() OVER (PARTITION BY run_id ORDER BY revision DESC)=1 "
                                      "ORDER BY created_at DESC", [self.project_id]).fetchall()
        return [json.loads(row[0]) for row in rows]

    def list(self):
        return self._summaries(None)

    def history(self, run_id):
        return self._summaries(_ref(run_id))

    def export(self, run_id, revision=None, format="gpkg"):
        from .scenario_exports import export_pair
        return export_pair(self.get(run_id, revision), format)

    def save_pair(self, *, run_id, stamp, scope, variants, comparability, trace, request_id):
        return self._commit(run_id, stamp, 0, request_id, "create", {
            "scope": scope, "variants": variants, "comparability": comparability, "trace": trace,
        })

    def edit(self, *, run_id, stamp, expected_revision, request_id, variant, edits, recompute):
        return self._commit(run_id, stamp, expected_revision, request_id, "edit",
                            {"variant": variant, "edits": edits}, recompute)

    def undo(self, *, run_id, stamp, expected_revision, request_id, recompute):
        return self._commit(run_id, stamp, expected_revision, request_id, "undo", {}, recompute)

    def adopt(self, *, run_id, stamp, expected_revision, request_id, variant, human_confirmed):
        if human_confirmed is not True:
            raise ScenarioError("HUMAN_CONFIRMATION_REQUIRED", 409)
        return self._commit(run_id, stamp, expected_revision, request_id, "adopt", {"variant": variant})

    def _commit(self, run_id, stamp, expected, request_id, operation, data, recompute=None):
        _ref(run_id)
        _ref(request_id)
        self._stamp(stamp)
        if type(expected) is not int or expected < (0 if operation == "create" else 1):
            raise ScenarioError("INVALID_REVISION")
        if operation in ("edit", "adopt") and data.get("variant") not in ("A", "B"):
            raise ScenarioError("UNKNOWN_VARIANT")
        data = _copy(data)
        stamp = _copy(stamp)
        request_hash = _digest([stamp, expected, operation, data])
        with _LOCK:
            path = self._path()
            if not path.exists() and operation != "create":
                raise ScenarioError("SCENARIO_NOT_FOUND", 404)
            with closing(duckdb.connect(str(path), config=_CONFIG)) as db:
                self._init(db)
                db.execute("BEGIN TRANSACTION")
                args = [self.project_id, run_id]
                current = self._row(db, run_id)
                if current is not None and current["stamp"] != stamp:
                    raise ScenarioError("SCENARIO_STALE", 409)
                replay = db.execute(
                    "SELECT request_hash,revision FROM planning_revisions "
                    "WHERE project_id=? AND run_id=? AND request_id=?", [*args, request_id]).fetchone()
                if replay is not None:
                    if replay[0] != request_hash:
                        raise ScenarioError("REQUEST_ID_REUSED", 409)
                    return self._row(db, run_id, replay[1])
                if not current and operation != "create":
                    raise ScenarioError("SCENARIO_NOT_FOUND", 404)
                if current and (current["revision"] != expected or current["adopted_variant"]):
                    raise ScenarioError("REVISION_CONFLICT", 409)
                if operation == "create":
                    meta = {"scope": data["scope"], "stamp": stamp, "trace": data["trace"],
                            "project_id": self.project_id, "run_id": run_id}
                    raw_meta = _json(meta)
                    if len(raw_meta.encode("utf-8")) > 64 * 1024 * 1024:
                        raise ScenarioError("SCOPE_TOO_LARGE", 413)
                    db.execute("INSERT INTO planning_runs VALUES (?,?,?)", [*args, raw_meta])
                    variants, comparison = data["variants"], data["comparability"]
                    undo = adopted = None
                else:
                    meta = {k:current[k] for k in ("scope", "stamp", "trace", "project_id", "run_id")}
                    variants, comparison = current["variants"], current["comparability"]
                    undo = adopted = None
                    if operation == "adopt":
                        adopted = data["variant"]
                    else:
                        source = current
                        if operation == "undo":
                            if not current["undo_revision"]:
                                raise ScenarioError("NO_UNDO", 409)
                            source = self._row(db, run_id, current["undo_revision"])
                            if source is None:
                                raise ScenarioError("BROKEN_HISTORY", 409)
                            undo = source["undo_revision"]
                        else:
                            undo = expected
                        collections = _copy({v:source["variants"][v]["features"] for v in ("A", "B")})
                        if operation == "edit":
                            _apply_edits(collections[data["variant"]], data["edits"])
                        variants, comparison = _copy(recompute(_copy(meta["scope"]), _copy(collections)))
                        _check_pair(variants, comparison)
                        if any(variants[v]["features"] != collections[v] for v in ("A", "B")):
                            raise ScenarioError("UNEXPECTED_GEOMETRY_CHANGE")
                _check_pair(variants, comparison)
                payload = {
                    "revision": expected + 1, "parent_revision": expected or None, "undo_revision": undo,
                    "adopted_variant": adopted, "operation": operation, "variants": variants,
                    "comparability": comparison, "created_at": datetime.now(timezone.utc).isoformat(),
                    "previous_digest": current["digest"] if current else None,
                }
                payload["digest"] = _digest({**meta, **payload})
                row = {**meta, **payload}
                encoded = _json(payload)
                if len(encoded.encode("utf-8")) > 8 * 1024 * 1024:
                    raise ScenarioError("REVISION_TOO_LARGE", 413)
                db.execute("INSERT INTO planning_revisions VALUES (?,?,?,?,?,?,?,?)",
                           [*args, row["revision"], request_id, request_hash,
                            _json(_summary(row)), encoded, row["created_at"]])
                db.execute("COMMIT")
                return row
