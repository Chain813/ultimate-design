"""Local GDAL writes synthetic fixtures; application input always travels as bytes."""
from io import BytesIO
import json
import stat
import struct
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import geopandas as gpd
import pyogrio
import pytest
from shapely.geometry import LineString, MultiLineString, MultiPoint, MultiPolygon, Point, Polygon, box, shape

from desktop.backend import project_overlays as data
from src.core import spatial_engine_v2 as spatial
from test_project_overlays import content, qa, upload, view  # noqa: F401


def dataset(tmp_path, geom, code=4326, title="场地甲", encoding="UTF-8"):
    path = tmp_path / "site.shp"
    frame = gpd.GeoDataFrame({"name": [title], "score": [0], "area": [1.25]}, geometry=[geom], crs=4326)
    pyogrio.write_dataframe(frame.to_crs(code), path, driver="ESRI Shapefile", encoding=encoding)
    ref = pyogrio.read_dataframe(path).to_crs(4326)
    assert ref.geometry[0].hausdorff_distance(geom) < 1e-8
    assert ref["name"][0] == title
    return {p.name: p.read_bytes() for p in tmp_path.glob("site.*")}


def archive(files):
    out = BytesIO()
    with ZipFile(out, "w", ZIP_DEFLATED) as z:
        for name, body in files.items():
            z.writestr(name, body)
    return out.getvalue()


def submit(qa, files, **kw):
    return upload(qa, archive(files), name="场地.ZIP", **kw)


def test_shape_roundtrip(qa, tmp_path):
    outer = box(103, 30, 104, 31)
    geom = MultiPolygon([Polygon(outer.exterior, [box(103.1, 30.1, 103.5, 30.8).exterior]), box(106, 33, 107, 34)])
    files = dataset(tmp_path, geom)
    result = submit(qa, files)
    assert result.status_code == 200, result.text
    doc = result.json()
    layer = doc["layers"][0]
    assert layer["name"] == "场地.ZIP" and layer["geometry_types"] == ["MultiPolygon"]
    assert layer["bbox"] == [103, 30, 107, 34] and layer["feature_count"] == 1
    qa.engine = spatial.SpatialEngineV2(qa.root)
    assert view(qa).json() == doc
    feature = content(qa, layer["id"], 1).json()["geojson"]["features"][0]
    assert shape(feature["geometry"]).equals(geom)
    assert feature["properties"] == {"name": "场地甲", "score": 0, "area": 1.25}
    assert submit(qa, files, auth={}).status_code == 401
    assert submit(qa, files, pid="b").status_code == 409
    assert submit(qa, files).status_code == 409
    again = submit(qa, files, rev=1).json()
    assert again["revision"] == 2 and again["layers"][0]["id"] != layer["id"]
    assert content(qa, layer["id"], 1).status_code == 409


@pytest.mark.parametrize("geom", [
    Point(104, 30), MultiPoint([(104, 30), (105, 31)]), LineString([(104, 30), (104, 31)]),
    MultiLineString([[(104, 30), (105, 31)], [(107, 33), (108, 32)]]), box(104, 30, 105, 31),
])
def test_projected_shapes(tmp_path, geom):
    files = dataset(tmp_path, geom, 3857)
    layer, body = data.prepare("map.zip", archive(files))
    result = shape(json.loads(body)["features"][0]["geometry"])
    assert result.geom_type == geom.geom_type and result.hausdorff_distance(geom) < 1e-8
    assert layer.bbox == pytest.approx(geom.bounds)


def changed(raw, pos, fmt, *values):
    body = bytearray(raw)
    struct.pack_into(fmt, body, pos, *values)
    return bytes(body)


def test_reject_structure_and_bad_data_without_saving(qa, tmp_path):
    files = dataset(tmp_path, Point(104, 30))
    for part in files:
        fewer = dict(files)
        del fewer[part]
        assert submit(qa, fewer).status_code == 422
    for key, value in [
        ("site.shp", changed(files["site.shp"], 112, "<d", float("nan"))),
        ("site.shp", changed(files["site.shp"], 112, "<d", 1_000_000)),
        ("site.shp", changed(files["site.shp"], 108, "<i", 11)),
        ("site.shx", changed(files["site.shx"], 100, ">i", 33)),
        ("site.dbf", changed(files["site.dbf"], 4, "<I", 9000)),
        ("site.cpg", b"unsupported"), ("site.prj", b"EPSG:4326"),
        ("site.prj", files["site.prj"].replace(b"6378137", b"6370000")),
    ]:
        assert submit(qa, {**files, key: value}).status_code == 422
    assert "PRJ" in submit(qa, {**files, "site.prj": b"unknown"}).json()["detail"]
    assert view(qa).json()["revision"] == 0 and not (qa.root / "a" / data.DB).exists()


def test_archive_policy(qa, tmp_path):
    files = dataset(tmp_path, Point(104, 30), title="a")
    del files["site.cpg"]
    link = ZipInfo("site.cpg")
    link.external_attr = (stat.S_IFLNK | 0o777) << 16
    for name in (link, "../site.cpg", "d/site.cpg", "D:/site.cpg", "other.cpg", "site.SHX", "site.zip"):
        assert submit(qa, {**files, name: b"UTF-8"}).status_code == 422
    assert submit(qa, {**files, "site.cpg": b"UTF-8", "site.txt": b"X"}).status_code == 422
    assert submit(qa, {**files, "site.shp": b"0" * 200000}).status_code == 413
    assert submit(qa, {**files, "site.dbf": b"0" * (data.MAX_BYTES+1)}).status_code == 413
    blob = archive(files)
    for raw in (blob[:-1], changed(blob, 39, "<I", 0), b"PK", b""):
        assert upload(qa, raw, name="broken.zip").status_code == 422
    assert view(qa).json()["revision"] == 0
    assert submit(qa, files).status_code == 200


def test_unknown_projection_is_not_guessed(qa, tmp_path):
    files = dataset(tmp_path, Point(104,30), code=32648)
    response = submit(qa, files)
    assert response.status_code == 422 and "PRJ" in response.json()["detail"]
    assert view(qa).json()["layers"] == []

def test_gbk_is_used_only_when_declared(tmp_path):
    files = dataset(tmp_path, Point(104, 30), title="ABCDEF")
    files["site.dbf"] = files["site.dbf"].replace(b"ABCDEF", "场地甲".encode("gbk"))
    files["site.cpg"] = b"GBK"
    _, body = data.prepare("site.zip", archive(files))
    assert json.loads(body)["features"][0]["properties"]["name"] == "场地甲"
    del files["site.cpg"]
    with pytest.raises(ValueError):
        data.prepare("site.zip", archive(files))


def test_small_archive_requires_real_stream_end_and_local_headers(monkeypatch):
    from desktop.backend.overlay_shapefile import BadShape, _bundle

    files = {f"x.{ext}": b"sample" for ext in ("shp", "shx", "dbf", "prj")}
    body = archive(files)
    with ZipFile(BytesIO(body)) as z:
        first = z.infolist()[0]
        offset = z.start_dir

    # Tiny synthetic inconsistencies; never read untrusted data with ZipFile.read().
    def forbid_unbounded(*args, **kwargs):
        pytest.fail("member output must be bounded during decompression")

    monkeypatch.setattr(ZipFile, "read", forbid_unbounded)
    assert _bundle(body)["shp"] == b"sample"
    for pos, fmt, val in ((6, "<H", 1), (8, "<H", 0), (14, "<I", 0), (22, "<I", 5), (30, "B", 65)):
        with pytest.raises(BadShape):
            _bundle(changed(body, first.header_offset + pos, fmt, val))
    for lpos, cpos, value in ((22, 24, 5), (22, 24, 7), (14, 16, 1)):
        with pytest.raises(BadShape):
            _bundle(changed(changed(body, lpos, "<I", value), offset+cpos, "<I", value))


def test_stored_and_streamed_archives():
    from desktop.backend.overlay_shapefile import _bundle

    class NonSeekable(BytesIO):
        def seek(self, *args):
            raise OSError

    for output, method in ((BytesIO(), 0), (NonSeekable(), ZIP_DEFLATED)):
        with ZipFile(output, "w", method) as z:
            for ext in ("shp", "shx", "dbf", "prj"):
                z.writestr(f"测绘.{ext}", b"small")
        assert _bundle(output.getvalue())["dbf"] == b"small"
