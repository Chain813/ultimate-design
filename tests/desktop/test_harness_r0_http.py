"""Offline route wiring checks against real S1/S2, local GIS and export engines."""
from io import BytesIO
import json
from secrets import token_urlsafe

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from PIL import Image

from desktop.backend.harness_r0.exports import read_gpkg_package
from desktop.backend.routers import harness_r0 as routes


@pytest.fixture
def harness(monkeypatch):
    state = {"project":"qa_project"}

    def active(pid=None):
        if pid is not None and pid != state["project"]:
            raise HTTPException(409,"Project switched")
        return None,state["project"],None

    monkeypatch.setattr(routes,"active_project",active)
    # Generate a disposable test-only credential; never read live settings.
    session_marker = token_urlsafe(18)
    monkeypatch.setenv("UD_SESSION_TOKEN", session_marker)
    app=FastAPI()
    app.include_router(routes.router)
    with TestClient(app,headers={"X-UD-Token": session_marker}) as client:
        yield client,state


def _start(client,skill_id,mode="fixture",**other):
    response = client.post("/api/v1/harness-r0/runs",json={
        "skill_id":skill_id,"mode":mode,"project_id":"qa_project","confirm_brief":True,
        "brief":{"goal":"Teaching task"},"project_version":1,**other})
    assert response.status_code==200,response.text
    x=response.json()
    assert x["skill_id"]==skill_id
    return "/api/v1/harness-r0/runs/"+x["run_ref"]


def test_fixture_end_to_end_compose_save_and_export(harness):
    client,_=harness
    url=_start(client,"renewal_variants")
    preview=client.post(url+"/preview",json={}).json()
    assert preview["status"]=="ok"
    assert [v["variant"] for v in preview["variants"]]==["A","B"]
    if all(v["status"]=="ok" for v in preview["variants"]):
        # A2 + B1 are each valid in their own alternatives but conflict together.
        mixed=client.post(url+"/composite",json={"artifact_ref":preview["artifact_ref"],
                          "selected_action_refs":["A2","B1"]}).json()
        assert mixed["status"]=="blocked"
    composed=client.post(url+"/composite",json={"artifact_ref":preview["artifact_ref"],
                           "selected_action_refs":["A1","B2"]}).json()
    assert composed["status"]=="ok",composed
    confirm={k:composed[k] for k in ("artifact_ref","action_set_sha256")}
    denied=client.post(url+"/save",json={**confirm,"human_confirmed":False})
    assert denied.status_code==409
    ok=client.post(url+"/save",json={**confirm,"human_confirmed":True})
    assert ok.status_code==200 and ok.json()["saved"] is True,ok.text
    repeat=client.post(url+"/save",json={**confirm,"human_confirmed":True})
    assert repeat.status_code==200 and repeat.json()["artifact_ref"]==confirm["artifact_ref"]
    image=client.get(url+"/exports/png")
    assert image.status_code==200
    img=Image.open(BytesIO(image.content))
    assert img.height==745 and img.width>=1840
    assert json.loads(img.info["Harness"])["synthetic"] is True
    bundle=client.get(url+"/exports/gpkg")
    assert bundle.status_code==200,bundle.text[:100] if bundle.status_code!=200 else ""
    opened=read_gpkg_package(bundle.content)
    assert "C" in opened["collections"] and "boundary" in opened["collections"]
    assert opened["manifest"]["artifact_ref"]==confirm["artifact_ref"]


def test_fixture_diagnostic_and_current_project_guard(harness):
    client,state=harness
    url=_start(client,"street_diagnosis")
    preview=client.post(url+"/preview",json={}).json()
    assert preview["status"]=="ok",preview
    assert not preview.get("variants")
    confirm={k:preview[k] for k in ("artifact_ref","action_set_sha256")}
    assert client.post(url+"/save",json={**confirm,"human_confirmed":True}).status_code==200
    state["project"]="other_project"
    assert client.get(url).status_code==409
    assert client.get(url+"/exports/geojson").status_code==409


def test_session_token_cannot_be_omitted(monkeypatch):
    monkeypatch.setenv("UD_SESSION_TOKEN", token_urlsafe(18))
    app=FastAPI()
    app.include_router(routes.router)
    with TestClient(app) as client:
        assert client.get("/api/v1/harness-r0/skills").status_code==401
