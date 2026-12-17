"""Parcel controls are per project and per shape; no display placeholder becomes a measurement."""
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from pyproj import Geod
from shapely.geometry import Polygon, box, mapping, shape

from desktop.backend.routers import diagnosis, site_assets
from src.core import spatial_engine_v2 as spatial
from src.core.runtime_adapter import bind_project

PID = "crowded_street"
BASE = "/api/v1/diagnosis"
DRAW = f"{BASE}/plots/draw"
LOCK = f"{BASE}/target-plot"
FUSED = f"{BASE}/fused-plots"
PRESET = f"{BASE}/plots/massing/preset"
X, Y = 151.206, -33.86
GEOD = Geod(ellps="WGS84")


def parcel(x=X, y=Y, w=10., h=10.):
    return box(x, y, GEOD.fwd(x,y,90,w)[0], GEOD.fwd(x,y,0,h)[1])


def draw(geom, **kwargs):
    return dict(project_id=PID, name="更新组团", coordinates=list(geom.exterior.coords), height_m=15, **kwargs)


def upload(client, layer, obj):
    blob = json.dumps({"type": "FeatureCollection", "features": obj})
    return client.post("/api/v1/assets/ingest/upload", data={"layer_type":layer,"project_id":PID},
                       files={"file":("site.geojson", blob)})


def feature(geom, **props):
    return dict(type="Feature", geometry=mapping(geom), properties=props)


@pytest.fixture
def project(tmp_path,monkeypatch):
    monkeypatch.setenv("UD_SESSION_TOKEN", "test-only")
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path))
    engine=spatial.SpatialEngineV2(tmp_path/"projects")
    monkeypatch.setattr(spatial, "get_spatial_engine_v2",lambda:engine)
    engine.create_project(PID, "Harbour",clone_default=False)
    registry=engine._ensure_registry()
    registry["active_project_id"]=PID
    engine._write_registry(registry)
    app=FastAPI()
    app.include_router(diagnosis.router)
    app.include_router(site_assets.router)
    try:
        with bind_project(PID), TestClient(app,headers={"X-UD-Token":"test-only"}) as client:
            response=upload(client,"boundary",[feature(box(X-.001,Y-.001,X+.002,Y+.002))])
            assert response.status_code==200,response.text
            yield client,engine,engine._get_connection(PID)
    finally:
        for conn in engine._connections.values():
            conn.close()


def test_measured_values_keep_nulls_and_correct_lot_area(project):
    client,_,db=project
    p=client.post(DRAW,json=draw(parcel())).json()["plot"]
    assert p["area_m2"]==pytest.approx(100,abs=.02)
    assert p["planned_gfa_m2"]==pytest.approx(100*p["planned_far"],abs=.1)
    for k in ("gvi_mean","svf_mean","traffic_load_mean","bldg_count","poi_count","far","avg_floor"):
        assert p[k] is None, k
    db.execute("INSERT INTO poi (lon,lat,geom) SELECT ?,?,ST_SetCRS(ST_Point(?,?), 'OGC:CRS84')",
               [X+.00002,Y+.00002]*2)
    installed=client.get(f"{BASE}/plots/massing").json()
    assert all(f["properties"]["gvi_mean"] is None for f in installed["massing"]["features"])
    q=installed["plots"][0]
    assert q["poi_count"]==1 and q["poi_density"]==pytest.approx(100,abs=.1)


def test_name_is_not_plot_identity_and_outdated_project_cannot_write(project):
    client,engine,db=project
    a,b=[client.post(DRAW,json=draw(parcel(x))).json()["plot"]["plot_id"] for x in (X,X+.0005)]
    before=client.post(LOCK,json={"project_id":PID,"plot_id":a}).json()["target_plot"]
    answer=client.put(f"{BASE}/plots/{b}/massing",json={"project_id":PID,"height_m":37})
    assert answer.status_code==200 and answer.json()["plot"]["effective_height_m"]==37
    assert client.get(LOCK).json()["target_plot"]==before
    old=engine.get_project_version(PID)
    for reply in (client.post(DRAW,json={**draw(parcel()),"project_id":"another"}),
                  client.post(PRESET,json={"project_id":"another","preset":"tod_intensive"}),
                  client.delete(f"{BASE}/plots/{a}",params={"project_id":"another"}),
                  client.put(f"{BASE}/plots/{a}/massing",json={"project_id":"another","height_m":81})):
        assert reply.status_code==409,reply.text
    assert engine.get_project_version(PID)==old
    assert db.execute("SELECT height_m FROM plot_massing_schemes ORDER BY plot_id").fetchall()==[(15.,),(37.,)]
    registry=engine._ensure_registry()
    registry["active_project_id"]="another"
    engine._write_registry(registry)
    assert client.post(DRAW,json=draw(parcel())).status_code==409


def test_input_failure_preserves_every_parcel(project):
    client,engine,db=project
    old=engine.get_project_version(PID)
    cross=Polygon([(X,Y),(X+.0003,Y+.0003),(X,Y+.0003),(X+.0003,Y)])
    for data in [draw(cross),draw(parcel(X+.02)),{**draw(parcel()),"coordinates":[*parcel().exterior.coords,None]},
                 {**draw(parcel()),"height_m":"not-a-number"},draw(parcel(),setback_m="inf")]:
        result=client.post(DRAW,json=data)
        assert result.status_code in (400,422),result.text
        assert engine.get_project_version(PID)==old
        assert db.execute("SELECT COUNT(*) FROM plots").fetchone()==(0,)


def test_reuse_of_same_name_id_must_not_reselect_unrelated_geometry(project):
    client,_,_=project
    client.post(DRAW,json=draw(parcel()))
    b=client.post(DRAW,json=draw(parcel(X+.0005))).json()["plot"]["plot_id"]
    assert client.post(LOCK,json={"project_id":PID,"plot_id":b}).status_code==200
    assert client.delete(f"{BASE}/plots/{b}",params={"project_id":PID}).status_code==200
    n=client.post(DRAW,json=draw(parcel(X+.001)))
    assert n.status_code==200
    assert not client.get(LOCK).json()["target_plot"]


def test_concave_footprints_never_cross_site_or_fill_inner_courtyard(project):
    client,_,_=project
    shell=box(X,Y,X+.001,Y+.001).difference(box(X+.00018,Y+.00015,X+.00082,Y+.00085))
    assert upload(client,"plots",[feature(shell,OBJECTID=23,name="街坊")]).status_code==200
    r=client.put(f"{BASE}/plots/23/massing",json={"project_id":PID,"height_m":23,"setback_m":3.})
    assert r.status_code==200,r.text
    projected=[f for f in r.json()["massing"]["features"] if f["properties"]["tier"]!="envelope"]
    assert projected
    for f in projected:
        assert shape(f["geometry"]).difference(shell).area < 1e-14


def test_reimported_id_cannot_receive_old_edit_or_be_deleted_as_sketch(project):
    client,_,db=project
    original=client.post(DRAW,json=draw(parcel())).json()["plot"]
    assert original["is_user_drawn"]
    pid=original["plot_id"]
    replacement=feature(parcel(X+.0008),name=original["name"],OBJECTID=pid)
    assert upload(client,"plots",[replacement]).status_code==200
    assert client.get(FUSED).json()["plots"][0]["is_user_drawn"] is False
    stamp=dict(project_id=PID,plot_shape_id=original["plot_shape_id"])
    r=client.put(f"{BASE}/plots/{pid}/massing",json=dict(stamp,height_m=89))
    assert r.status_code==409
    assert client.delete(f"{BASE}/plots/{pid}",params=stamp).status_code==409
    assert client.delete(f"{BASE}/plots/{pid}",params=dict(project_id=PID)).status_code==400
    assert db.execute("SELECT COUNT(*) FROM plots").fetchone()==(1,)
    assert db.execute("SELECT COUNT(*) FROM plot_massing_schemes").fetchone()==(0,)


def test_final_small_sketch_can_be_removed_and_setback_must_not_invent_footprint(project):
    client,_,db=project
    r=client.post(DRAW,json=draw(parcel(w=4,h=10),setback_m=5))
    assert r.status_code==200,r.text
    data=r.json()
    assert [f["properties"]["tier"] for f in data["massing"]["features"]]==["envelope"]
    assert data["massing"]["features"][0]["properties"]["massing_warning"]
    pid=data["plot"]["plot_id"]
    assert client.delete(f"{BASE}/plots/{pid}",params=dict(project_id=PID)).status_code==200
    assert db.execute("SELECT COUNT(*) FROM plots").fetchone()==(0,)


def test_legacy_500m2_floor_corrected_without_rewriting_source(project):
    client,_,db=project
    client.post(DRAW,json=draw(parcel()))
    db.execute("UPDATE plots SET shape_area=500; UPDATE fused_plots SET area_m2=500;")
    row=client.get(FUSED).json()["plots"][0]
    assert row["area_m2"]==pytest.approx(100,abs=.05)
    assert row["planned_gfa_m2"]==pytest.approx(100*row["planned_far"],abs=.2)
    assert db.execute("SELECT shape_area FROM plots").fetchone()==(500.,)
