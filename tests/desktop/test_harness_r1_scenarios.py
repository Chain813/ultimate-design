"""Real on-disk workspace pair, revisions, identity and GIS interchange."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json

import pyogrio
import pytest
from shapely.geometry import shape

from desktop.backend.harness_r1.scenarios import ScenarioStore, ScenarioError


def point(x=120.001, y=31.0):
    return {"type": "Point", "coordinates": [x, y]}


STAMP = {"project_id": "river", "project_version": 3, "input_digest": "a"*64,
         "boundary_revision": "b"*32, "rule_set_id": "walk.v1"}
SCOPE = {"crs": "EPSG:4326", "walk_network": {"edges": []}, "name": "河畔", "boundary": {
    "type": "Polygon", "coordinates": [[[119., 30.], [121., 30.], [121., 32.], [119., 32.], [119., 30.]]]}}


def geometry(variant):
    x = 120.001 if variant == "A" else 120.101

    def f(kind, g):
        ref = variant + "_" + kind
        return {"type": "Feature", "id": ref, "geometry": g,
                "properties": {"feature_ref": ref, "kind": kind, "candidate_ref": "c_" + variant,
                               "source_ref": "source_" + variant, "evidence_refs": ["ev1", "ev2"],
                               "name": "社区", "is_test": True, "missing": None}}

    return {"type": "FeatureCollection", "features": [
        f("entrance", point(x)),
        f("walk_link", {"type": "LineString", "coordinates": [[x-.001, 31.], [x, 31.]]}),
        f("service_use", {"type": "Polygon", "coordinates": [
            [[x-.0005, 30.9995], [x+.0005, 30.9995], [x+.0005, 31.0005], [x-.0005, 31.0005], [x-.0005, 30.9995]]]}),
    ]}


def compute(scope, collections):
    assert scope["walk_network"]["edges"] == []
    variants = {}
    for variant, fc in collections.items():
        geo = {f["properties"]["kind"]: f["geometry"] for f in fc["features"]}
        entry = geo["entrance"]["coordinates"]
        if geo["walk_link"]["coordinates"][-1] != entry or not shape(geo["service_use"]).covers(shape(geo["entrance"])):
            raise ValueError("INCOMPATIBLE_GEOMETRY")
        variants[variant] = {"features": fc, "receipt": {"status": "ok", "metrics": {"x": entry[0]}}}
    return variants, {"status": "ok", "comparable": True}


def initial():
    variants, cmp = compute(SCOPE, {v: geometry(v) for v in "AB"})
    return dict(run_id="run1", stamp=deepcopy(STAMP), scope=deepcopy(SCOPE), variants=variants,
                comparability=cmp, trace=[{"tool": "gis", "step": 1}], request_id="start")


def req(revision, token):
    return dict(run_id="run1", stamp=deepcopy(STAMP), expected_revision=revision, request_id=token)


def edit(revision=1, token="edit", x=120.0011):
    return {**req(revision, token), "variant": "A", "recompute": compute,
            "edits": [{"feature_ref": "A_entrance", "geometry": point(x)}]}


@pytest.fixture
def store(tmp_path):
    return ScenarioStore(tmp_path, "river")


def conflict(fn, *args, **kw):
    with pytest.raises(ScenarioError) as e:
        fn(*args, **kw)
    assert e.value.status_code == 409, e.value


def test_pair_survives_close_and_does_not_write_baseline(store, tmp_path):
    original = tmp_path / "workspace.duckdb"
    original.write_bytes(b"baseline")
    assert store.list() == []
    a = initial()
    saved = store.save_pair(**a)
    assert saved["revision"] == 1 and saved["undo_revision"] is None
    assert store.save_pair(**initial()) == saved
    a["scope"]["walk_network"]["edges"].append(1)
    saved["variants"]["A"].clear()
    cold = ScenarioStore(tmp_path, "river")
    assert cold.get("run1")["variants"] == initial()["variants"]
    assert cold.get("run1")["scope"] == SCOPE
    assert len(cold.list()) == 1
    assert original.read_bytes() == b"baseline"
    other = ScenarioStore(tmp_path, "east")
    assert other.list() == []
    with pytest.raises(ScenarioError):
        other.get("run1")
    conflict(other.save_pair, **initial())


def test_edit_atomic_link_endpoint_original_immutable_and_undo_chain(store):
    one = store.save_pair(**initial())
    two = store.edit(**edit())
    assert store.edit(**edit()) == two
    assert two["variants"]["A"]["receipt"]["metrics"]["x"] == 120.0011
    assert two["variants"]["B"] == one["variants"]["B"]
    assert two["digest"] != one["digest"]
    assert two["undo_revision"] == 1
    store.edit(**edit(2, "second", 120.0012))
    four = store.undo(**req(3, "undo1"), recompute=compute)
    assert four["variants"] == two["variants"]
    five = store.undo(**req(4, "undo2"), recompute=compute)
    assert five["variants"] == one["variants"]
    conflict(store.undo, **req(5, "undo3"), recompute=compute)
    assert store.get("run1", 1) == one
    assert [x["revision"] for x in store.history("run1")] == [5, 4, 3, 2, 1]


def test_adoption_human_confirmation_and_pin(store):
    store.save_pair(**initial())
    conflict(store.adopt, **req(1, "decision"), variant="A", human_confirmed=False)
    row = store.adopt(**req(1, "decision"), variant="B", human_confirmed=True)
    assert row["adopted_variant"] == "B" and row["revision"] == 2
    assert store.adopt(**req(1, "decision"), variant="B", human_confirmed=True) == row
    conflict(store.edit, **edit(2))
    conflict(store.undo, **req(2, "undo1"), recompute=compute)
    assert store.get("run1", 1)["adopted_variant"] is None


@pytest.mark.parametrize("field", list(STAMP))
def test_input_changed_is_never_a_rebase(store, field):
    store.save_pair(**initial())
    payload = edit()
    payload["stamp"][field] = 4 if field == "project_version" else "f" * len(STAMP[field])
    conflict(store.edit, **payload)
    assert store.get("run1")["revision"] == 1


def test_bad_write_is_atomic_and_failed_token_reusable(store):
    bad = initial()
    bad["variants"]["B"]["features"]["features"][0]["geometry"] = point(float("nan"))
    with pytest.raises(ScenarioError):
        store.save_pair(**bad)
    assert not store.list()
    first = store.save_pair(**initial())
    with pytest.raises(ValueError):
        store.edit(**edit(x=120.002))
    assert store.get("run1") == first
    second = store.edit(**edit())
    conflict(store.edit, **edit(2, "edit", 120.0013))
    conflict(store.edit, **edit(1, "newid", 120.0013))
    assert store.get("run1") == second


def test_concurrent_writers_are_serialized_at_revision(store, tmp_path):
    store.save_pair(**initial())

    def submit(i):
        try:
            return ScenarioStore(tmp_path, "river").edit(**edit(1, f"req{i}", 120.00105+i*.00001))["revision"]
        except ScenarioError as e:
            return e.status_code
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sorted(pool.map(submit, range(4))) == [2, 409, 409, 409]
    assert store.get("run1")["revision"] == 2


def test_typed_gpkg_and_geojson_include_both_variants_and_stable_ids(store, tmp_path):
    row = store.save_pair(**initial())
    store.edit(**edit())
    path = tmp_path / "方案 A.B.gpkg"
    path.write_bytes(store.export("run1", revision=1))
    assert set(pyogrio.list_layers(path)[:, 0]) == {"entrance", "walk_link", "service_use"}
    fc = json.loads(store.export("run1", 1, "geojson"))
    assert len(fc["features"]) == 6
    for kind in ("entrance", "walk_link", "service_use"):
        table = pyogrio.read_dataframe(path, layer=kind)
        assert table.crs.to_epsg() == 4326 and len(table) == 2
        for rec in table.itertuples():
            assert rec.feature_ref == f"{rec.variant}_{kind}"
            assert rec.source_ref == f"source_{rec.variant}"
            assert rec.revision == 1
            feature = next(f for f in row["variants"][rec.variant]["features"]["features"] if f["id"] == rec.feature_ref)
            assert shape(feature["geometry"]).normalize().equals_exact(rec.geometry.normalize(), 1e-9)
            assert json.loads(rec.properties_json) == feature["properties"]
    assert store.get("run1")["revision"] == 2


def test_reject_failed_comparison_after_meta_insert_can_retry(store):
    draft = initial()
    draft["comparability"]["comparable"] = False
    with pytest.raises(ScenarioError):
        store.save_pair(**draft)
    assert store.list() == []
    assert store.save_pair(**initial())["revision"] == 1


def test_invalid_payloads_leave_revision_unmodified(store):
    original = store.save_pair(**initial())
    for operations in [
        [{"feature_ref":"B_entrance", "geometry": point()}],
        [{"feature_ref":"A_entrance", "geometry": point(True,31)}],
        [{"feature_ref":"A_entrance", "geometry": point(), "id": "x"}],
        [{"feature_ref":"A_entrance", "geometry": point(), "properties":{"mode":"new"}}],
        [{"feature_ref":"A_entrance", "geometry": point()}, {"feature_ref":"A_entrance","geometry":point()}],
        [{"feature_ref":"A_service_use", "geometry": point()}],
        [{"feature_ref":"A_service_use", "geometry":{"type":"Polygon","coordinates":[[[120,30],[121,30],[121,31]]]}}],
    ]:
        with pytest.raises(ScenarioError):
            store.edit(**{**edit(), "edits": operations})
        assert store.get("run1") == original


def test_mixed_polygon_types_in_gpkg_with_projected_metrics(store, tmp_path):
    draft = initial()
    data = draft["variants"]
    polygon = data["B"]["features"]["features"][2]["geometry"]
    polygon.update(type="MultiPolygon",coordinates=[polygon["coordinates"]])
    for variant in data.values():
        variant["receipt"]["metrics"].update(service_use_area_m2=42.3, proposed_walk_m=3.4, analysis_crs="EPSG:32651")
    store.save_pair(**draft)
    name = tmp_path / "mixed.gpkg"
    name.write_bytes(store.export("run1"))
    layer = pyogrio.read_dataframe(name, layer="service_use")
    assert set(layer.geom_type) == {"Polygon", "MultiPolygon"}
    assert set(layer.analysis_crs) == {"EPSG:32651"}
    assert set(layer.area_m2) == {42.3}
    assert set(pyogrio.read_dataframe(name, layer="walk_link").length_m) == {3.4}


def test_projected_coverage_and_path_lineage_are_preserved(store, tmp_path):
    draft = initial()
    data = draft["variants"]
    data["A"]["features"]["features"][1]["properties"]["path_origin"] = "generated_straight"
    data["A"]["receipt"]["metrics"]["coverage"] = {"total": 10, "covered": 0, "unknown": 1, "ratio": None}
    data["B"]["receipt"]["metrics"]["coverage"] = {"total": 10, "covered": 0, "unknown": 0, "ratio": 0.0}
    store.save_pair(**draft)
    name = tmp_path / "lineage.gpkg"
    name.write_bytes(store.export("run1"))
    table = pyogrio.read_dataframe(name, layer="walk_link").set_index("variant")
    assert table.at["A", "path_origin"] == "generated_straight"
    assert table.at["A", "coverage_unknown"] == 1 and table.at["A", "coverage_covered"] == 0
    assert table.coverage_ratio.isna()["A"] and table.at["B", "coverage_ratio"] == 0
