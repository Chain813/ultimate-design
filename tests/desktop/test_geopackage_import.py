"""GeoPackage exports may contain many layers; never silently import the first one."""
from zipfile import ZipFile

from fastapi import FastAPI
from fastapi.testclient import TestClient
import geopandas as gpd
import pandas as pd
import pyogrio
import pytest
from shapely.geometry import box

from desktop.backend.routers import site_assets
from src.core.runtime_adapter import bind_project
from test_import_crs import PID, REGION, URL, qa  # noqa: F401


def upload_file(path):
    app = FastAPI()
    app.include_router(site_assets.router)
    with bind_project(PID), TestClient(app, headers={"X-UD-Token": "synthetic"}) as client:
        return client.post(URL + "/ingest/upload", data={"project_id": PID, "layer_type": "boundary"},
                           files={"file": (path.name, path.read_bytes())})


@pytest.mark.parametrize("entry", ["local", "upload", "zip", "plots"])
def test_ambiguous_geopackage_cannot_replace_a_saved_layer(qa, tmp_path, entry):
    # Both polygon layers pass a geometry-type check; only the user can choose the right one.
    assert qa.upload(REGION).status_code == 200
    before = qa.snapshot()
    source = tmp_path / "many.gpkg"
    for name, geom in (("blocks", box(106, 32, 106.01, 32.01)), ("study_area", box(104, 30, 104.01, 30.01))):
        layer = gpd.GeoDataFrame({"name": [name]}, geometry=[geom], crs=4326)
        pyogrio.write_dataframe(layer, source, driver="GPKG", layer=name)
    assert {name for name, _ in pyogrio.list_layers(source)} == {"blocks", "study_area"}
    if entry == "plots":
        with pytest.raises(ValueError, match="单独"):
            qa.engine.ingest_local_file("plots", source, PID)
    else:
        if entry == "local":
            response = qa.local(source)
        elif entry == "upload":
            response = upload_file(source)
        else:
            archive = source.with_suffix(".zip")
            with ZipFile(archive, "w") as z:
                z.write(source, "layers/many.gpkg")
            response = qa.local(archive)
        assert response.status_code == 422, (entry, response.status_code, qa.snapshot()[1]["fit_bbox"])
        assert "图层" in response.json()["detail"] and "单独" in response.json()["detail"]
    assert qa.snapshot() == before
    qa.readback()


@pytest.mark.parametrize("metadata", [False, True])
def test_one_spatial_layer_still_imports_and_exports(qa, tmp_path, metadata):
    source = tmp_path / "one.gpkg"
    if metadata:
        pyogrio.write_dataframe(pd.DataFrame({"text": ["notes"]}), source, driver="GPKG", layer="notes")
    frame = gpd.GeoDataFrame({"name": ["自定义红线"]}, geometry=[REGION], crs=4326)
    pyogrio.write_dataframe(frame.to_crs(3857), source, driver="GPKG", layer="研究边界")
    assert qa.local(source).status_code == 200
    qa.readback()


def test_metadata_only_cannot_replace_the_saved_layer(qa, tmp_path):
    assert qa.upload(REGION).status_code == 200
    before = qa.snapshot()
    source = tmp_path / "metadata.gpkg"
    pyogrio.write_dataframe(pd.DataFrame({"text": ["notes"]}), source, driver="GPKG", layer="notes")
    response = qa.local(source)
    assert response.status_code == 422 and "空间图层" in response.json()["detail"]
    assert qa.snapshot() == before
