"""Analysis hillshade: geometry, illumination, sample support and project ownership."""
import base64
from io import BytesIO
import json
import os
from pathlib import Path

import numpy as np
from PIL import Image, TiffImagePlugin
import pytest
from pyproj import Transformer

from test_diagnosis_ownership import PID, scene  # noqa: F401
from test_plot_observations import client_for

BBOX = [104, 30, 104.012, 30.012]
GEO = [104, 30.012, 0.0001, 0.0001]


def tif(values, epsg=4326, ref=GEO, point=False, null=None):
    tags = TiffImagePlugin.ImageFileDirectory_v2()
    tags.tagtype.update({33550: 12, 33922: 12, 34735: 3, 42113: 2})
    x, y, dx, dy = ref
    if point:
        x += dx / 2
        y -= dy / 2
    tags[33550] = (dx, dy, 0.)
    tags[33922] = (0., 0., 0., x, y, 0.)
    if epsg:
        key = 2048 if epsg == 4326 else 3072
        tags[34735] = (1, 1, 0, 2, 1025, 0, 1, int(point) + 1, key, 0, 1, epsg)
    if null is not None:
        tags[42113] = str(null)
    out = BytesIO()
    Image.fromarray(values).save(out, format="TIFF", tiffinfo=tags)
    out.seek(0)
    return out


def shade(f, bbox=BBOX, name="local.tif"):
    from src.engines.map_relief import make_relief
    return make_relief(f, name, bbox)


def image(payload):
    im = Image.open(BytesIO(base64.b64decode(payload["png"])))
    assert im.size == tuple(payload["grid"]) and im.mode == "RGBA"
    return np.asarray(im)


def test_metric_northwest_illumination_and_pixel_centers():
    south, east = np.indices((120, 120), dtype=np.float32)
    flat = shade(tif(east * 0))
    assert flat["coverage"] > .90 and flat["crs"] == "EPSG:4326"
    assert flat["resolution_m"] == pytest.approx([9.65, 11.09], abs=.02)
    assert flat["grid"] == [120, 120]
    assert flat["source"] == "local" and flat["bounds"] == BBOX
    neutral = image(flat)[60, 60, 0]
    for rise in (east, south):
        bright = image(shade(tif(rise)))
        dark = image(shade(tif(-rise)))
        assert bright[60, 60, 0] > neutral > dark[60, 60, 0]
    ridge = ((east > 63) * 20 + (south > 50) * 20).astype("float32")
    a = image(shade(tif(ridge)))
    b = image(shade(tif(ridge, point=True)))
    np.testing.assert_array_equal(a, b)
    assert 62 <= a[15, :, 0].argmax() <= 64
    assert 49 <= a[:, 15, 0].argmax() <= 51


def test_projected_and_geographic_samples_align():
    transform = Transformer.from_crs(4326, 3857, always_xy=True)
    w, s = transform.transform(*BBOX[:2])
    e, n = transform.transform(*BBOX[2:])
    ref = [w, n, (e-w)/120, (n-s)/120]
    ridge = np.zeros((120, 120), dtype="float32")
    ridge[:, 50:] = 20
    p = shade(tif(ridge, epsg=3857, ref=ref))
    assert p["crs"] == "EPSG:3857"
    assert p["grid"] == [120, 120]
    assert 48 <= image(p)[20,:,0].argmax() <= 50


def test_missing_elevation_is_transparent_instead_of_zero_or_fake_wall():
    z = np.full((120,120), -5, dtype="float32")
    z[40:60,40:60] = -9999
    p = shade(tif(z, null=-9999))
    rgba = image(p)
    assert 0.85 < p["coverage"] < 0.98
    assert rgba[50,50,3] == 0 and rgba[80,80,3] == 255
    assert np.unique(rgba[:,:,0][rgba[:,:,3]>0]).size == 1
    shifted = image(shade(tif(z), [103.994, 30, 104.006, 30.012]))
    assert shifted[60,15,3] == 0 and shifted[60,90,3] == 255


def test_reject_rgb_unlocated_unknown_all_missing_or_disjoint_sources():
    z = np.zeros((120,120),dtype="float32")
    for f in [tif(np.zeros((120,120,3),dtype="uint8")),tif(z,epsg=None),tif(z,null=0),
              tif(z,ref=[106,33,.0001,.0001]),BytesIO(b"not a raster")]:
        with pytest.raises(ValueError):
            shade(f)


def test_uploaded_relief_requires_live_project_and_matching_stamp(scene, monkeypatch):
    engine,db,registry=scene
    with client_for(scene,monkeypatch) as c:
        def run():
            return c.post("analysis-map/relief",data={"project_id": PID, "diagnosis_stamp": "1:1",
               "bounds":json.dumps(BBOX)}, files={"file":("sample.tif",tif(np.zeros((120,120),dtype="float32")))})
        r=run()
        assert r.status_code==200,r.text[:220]
        assert r.json()["project_id"]==PID and r.json()["diagnosis_stamp"]=="1:1"
        assert "path" not in r.json() and "file" not in r.json()
        registry.stamp+=1
        assert run().status_code==409


@pytest.mark.skipif(not os.environ.get("UD_TEST_GLO30"), reason="Use explicit local GLO-30 sample only")
def test_private_glo30_example(tmp_path, scene, monkeypatch):
    path = Path(os.environ["UD_TEST_GLO30"])
    bbox = [float(x) for x in os.environ["UD_TEST_VIEW"].split(",")]
    with client_for(scene,monkeypatch) as c, path.open("rb") as f:
        res = c.post("analysis-map/relief",data={"project_id": PID, "diagnosis_stamp": "1:1",
                     "bounds":json.dumps(bbox)},files={"file":(path.name,f,"image/tiff")})
        assert res.status_code == 200, res.text[:350]
        p = res.json()
    assert p["source"] == "glo30" and p["crs"] == "EPSG:4326"
    assert p["coverage"]==1 and 21.9 < p["resolution_m"][0] < 22.8
    assert 5 < image(p)[:,:,0].std() < 35
    out=tmp_path/"relief.json"
    out.write_text(json.dumps(p),encoding="utf8")
    print("Local relief:",out,p["resolution_m"],p["grid"])
