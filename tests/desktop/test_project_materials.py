"""Project materials use only ephemeral registries, synthetic files and the authenticated local router."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import os
from types import SimpleNamespace
import zipfile

from docx import Document
import duckdb
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pptx import Presentation
from pptx.util import Inches
import pymupdf as fitz
import pytest

from desktop.backend import materials_parser as parser, project_materials as storage
from desktop.backend.routers import project_materials as api
from src.core import spatial_engine_v2 as spatial
from src.core.runtime_adapter import bind_project

URL = "/api/v1/project-materials"
AUTH = {"X-UD-Token": "fixture"}


@pytest.fixture()
def qa(tmp_path, monkeypatch):
    monkeypatch.setenv("UD_SESSION_TOKEN", "fixture")
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path))
    root = tmp_path / "projects"
    engine = spatial.SpatialEngineV2(root)
    registry = engine._ensure_registry()
    protected = ("workspace.duckdb", "custom_rag_knowledge.json", "stage_bus.json")
    for pid in ("a", "b"):
        registry["projects"][pid] = {"project_id": pid}
        (root / pid).mkdir()
        for file in protected:
            (root / pid / file).write_bytes(b"synthetic sentinel, do not read or write")
    registry["active_project_id"] = "a"
    engine._write_registry(registry)
    state = SimpleNamespace(root=root, engine=engine, key="a")
    monkeypatch.setattr(spatial, "get_spatial_engine_v2", lambda: state.engine)

    def forbidden(*args, **kwargs):
        pytest.fail("Document import must not load GIS or send HTTP requests")

    monkeypatch.setattr(spatial.SpatialEngineV2, "_get_connection", forbidden)
    monkeypatch.setattr(spatial.SpatialEngineV2, "ensure_project_initialized", forbidden)
    monkeypatch.setattr("requests.sessions.Session.request", forbidden)
    app = FastAPI()

    @app.middleware("http")
    async def project(request, call_next):
        with bind_project(state.key):
            return await call_next(request)

    app.include_router(api.router)
    with TestClient(app) as state.client:
        yield state
    for pid in ("a", "b"):
        for file in protected:
            assert (root / pid / file).read_bytes() == b"synthetic sentinel, do not read or write"


def upload(qa, name, raw, *, pid="a", auth=AUTH, extra=None):
    return qa.client.post(
        URL + "/upload",
        headers=auth,
        data={"project_id": pid, **(extra or {})},
        files={"file": (name, raw, "application/octet-stream")},
    )


def read(qa, pid="a", item=None):
    return qa.client.get(URL + ("/" + item if item else ""), headers=AUTH, params={"project_id": pid})


def switch(qa, pid):
    registry = qa.engine._ensure_registry()
    registry["active_project_id"] = pid
    qa.engine._write_registry(registry)
    qa.key = pid


def picture():
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (8, 8), "navy").save(buf, format="PNG")
    return buf.getvalue()


def pdf(pages=("规划一", "规划二"), *, encrypted=False):
    with fitz.open() as doc:
        for text in pages:
            page = doc.new_page()
            if text is None:
                page.insert_image(fitz.Rect(50, 50, 80, 80), stream=picture())
            elif text:
                page.insert_text((50, 50), text, fontname="china-s")
        if encrypted:
            return doc.tobytes(encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="synthetic", owner_pw="synthetic")
        return doc.tobytes()


def docx(title="章一", *, image=False):
    doc = Document()
    if image:
        doc.add_picture(io.BytesIO(picture()))
    else:
        doc.add_heading(title, 1)
        doc.add_paragraph("")
        doc.add_paragraph("保留中文与 café。")
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def pptx(*, image=False):
    deck = Presentation()
    for text in ("幻灯甲", "幻灯乙"):
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        if image:
            slide.shapes.add_picture(io.BytesIO(picture()), 0, 0)
        else:
            slide.shapes.add_textbox(0, 0, Inches(3), Inches(2)).text = text
    order = deck.slides._sldIdLst
    order.insert(0, order[-1])
    buf = io.BytesIO()
    deck.save(buf)
    return buf.getvalue()


def rewrite(raw, entry, value):
    buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw)) as old, zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as new:
        for name in old.namelist():
            if name != entry:
                new.writestr(name, old.read(name))
        new.writestr(entry, value)
    return buf.getvalue()


@pytest.mark.parametrize(
    ("name", "factory", "expected"),
    [
        ("测绘.PDF", pdf, [(1, "规划一"), (2, "规划二")]),
        ("合同.docx", docx, [(1, "章一"), (3, "保留中文与 café。")]),
        ("汇报.pptx", pptx, [(1, "幻灯乙"), (2, "幻灯甲")]),
    ],
)
def test_structured_utf8_private_original_and_restart(qa, name, factory, expected):
    raw = factory()
    response = upload(qa, name, raw)
    assert response.status_code == 200, response.text
    receipt = response.json()
    item = receipt["item"]
    assert receipt["duplicate"] is False and receipt["project_id"] == "a"
    assert item["name"] == name and item["sha256"] == hashlib.sha256(raw).hexdigest()
    assert item["upload_status"] == "stored" and item["ai_status"] == "disconnected"
    assert item["parse_status"] == "parsed" and item["size_bytes"] == len(raw)
    assert not any(k in receipt for k in ("path", "blocks", "url", "original"))
    qa.engine = spatial.SpatialEngineV2(qa.root)
    assert read(qa).json() == {"project_id": "a", "items": [item]}
    assert read(qa).headers["cache-control"] == "no-store"
    detail = read(qa, item=item["id"]).json()
    assert detail["project_id"] == "a" and detail["item"] == item
    assert [(b["number"], b["text"]) for b in detail["blocks"]] == expected
    assert detail["blocks"][0]["heading"] is (factory is docx)
    with duckdb.connect(str(qa.root / "a" / storage.DB), read_only=True) as db:
        assert db.execute("SELECT original FROM materials").fetchone()[0] == raw
    assert qa.client.delete(URL + "/" + item["id"], headers=AUTH, params={"project_id": "a"}).status_code == 405


def test_dedup_races_and_cross_project_isolation(qa):
    raw = docx()
    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda name: upload(qa, name, raw), ["甲.docx", "乙.docx"]))
    assert all(r.status_code == 200 for r in responses)
    first, second = [r.json() for r in responses]
    assert first["item"] == second["item"] and first["duplicate"] != second["duplicate"]
    item = first["item"]
    assert len(read(qa).json()["items"]) == 1
    assert upload(qa, item["name"], docx("另一个内容")).json()["item"]["id"] != item["id"]
    assert len(read(qa).json()["items"]) == 2
    assert read(qa, "b").status_code == upload(qa, "b.docx", raw, pid="b").status_code == 409
    switch(qa, "b")
    assert read(qa, "b").json()["items"] == []
    assert read(qa, "b", item["id"]).status_code == 404
    assert read(qa, "a", item["id"]).status_code == 409
    other = upload(qa, "甲.docx", raw, pid="b").json()
    assert not other["duplicate"] and other["item"]["id"] != item["id"]


def test_auth_bytes_only_or_wrong_project_before_parse(qa, monkeypatch):
    assert qa.client.get(URL).status_code == upload(qa, "x.pdf", b"x", auth={}).status_code == 401
    assert qa.client.post(URL + "/upload", headers=AUTH, json={"file_path": "x"}).status_code == 415
    for name in ("../x.pdf", "x.txt", "http://example.invalid/x.pdf", "bad\u202ey.pdf", "x.doc", "a.zip"):
        assert upload(qa, name, b"bad").status_code == 422
    assert upload(qa, "a.pdf", pdf(), extra={"file_path": "foo"}).status_code == 422
    assert upload(qa, "a.pdf", pdf(), pid="../a").status_code == 422
    assert (
        qa.client.post(
            URL + "/upload",
            headers=AUTH,
            data={"project_id": "a"},
            files=[("file", ("a.pdf", b"a")), ("file", ("b.pdf", b"b"))],
        ).status_code
        == 422
    )
    monkeypatch.setattr(parser, "parse", lambda *a: pytest.fail("Must reject before parsing"))
    assert upload(qa, "a.pdf", pdf(), pid="b").status_code == 409
    monkeypatch.delenv("UD_SESSION_TOKEN")
    assert read(qa).status_code == 503
    assert not (qa.root / "a" / storage.DB).exists()


def test_project_switch_during_parse_cannot_publish(qa, monkeypatch):
    original = parser.parse

    def switched(*args):
        result = original(*args)
        switch(qa, "b")
        return result

    monkeypatch.setattr(parser, "parse", switched)
    assert upload(qa, "sample.docx", docx()).status_code == 409
    assert all(not (qa.root / key / storage.DB).exists() for key in ("a", "b"))


@pytest.mark.parametrize(
    ("name", "make"),
    [
        ("扫描件.pdf", lambda: pdf([None])),
        ("图.docx", lambda: docx(image=True)),
        ("图.pptx", lambda: pptx(image=True)),
    ],
)
def test_image_only_needs_ocr_never_claims_ai_access(qa, name, make):
    item = upload(qa, name, make()).json()["item"]
    assert item["parse_status"] == "needs_ocr" and item["ai_status"] == "disconnected"
    assert item["image_units"] > 0 and item["text_units"] == item["character_count"] == 0
    assert read(qa, item=item["id"]).json()["blocks"] == []


def test_truthful_partial_blank_and_truncated_text(qa, monkeypatch):
    assert upload(qa, "空页.pdf", pdf([""])).json()["item"]["parse_status"] == "no_text"
    mixed = upload(qa, "混合.pdf", pdf([None, "文字"])).json()["item"]
    assert mixed["parse_status"] == "partial" and mixed["image_units"] == mixed["text_units"] == 1
    monkeypatch.setattr(parser, "MAX_PAGES", 1)
    limited = upload(qa, "分页.pdf", pdf()).json()["item"]
    assert limited["total_units"] == 2 and limited["processed_units"] == 1
    assert limited["truncated"] and limited["parse_status"] == "partial"
    monkeypatch.setattr(parser, "MAX_CHARS", 2)
    limited = upload(qa, "长文.docx", docx("章节一")).json()["item"]
    assert limited["character_count"] == 2 and limited["parse_status"] == "partial"
    assert read(qa, item=limited["id"]).json()["blocks"][0]["text"] == "章节"


def test_corrupt_encrypted_or_mismatched_documents_have_no_success_record(qa):
    for name, raw in [
        ("伪造.pdf", b"%PDF-0\n%%EOF"),
        ("加密.pdf", pdf(encrypted=True)),
        ("空.pdf", b""),
        ("错误.docx", pptx()),
        ("错误.pptx", docx()),
        ("损坏.docx", b"PK\x03\x04bad"),
        ("路径.docx", rewrite(docx(), "../word/x", b"x")),
        ("XXE.docx", rewrite(docx(), "word/document.xml", b'<!DOCTYPE a [<!ENTITY x "test">]><a>&x;</a>')),
        ("坏链.pptx", rewrite(pptx(), "ppt/_rels/presentation.xml.rels", b"<Relationships/>")),
    ]:
        assert upload(qa, name, raw).status_code == 422, name
    assert read(qa).json()["items"] == []
    assert not (qa.root / "a" / storage.DB).exists()


def test_original_archive_and_project_limits_fail_closed(qa, monkeypatch):
    raw = docx()
    with monkeypatch.context() as m:
        m.setattr(parser, "MAX_MEMBERS", 2)
        assert upload(qa, "too-many.docx", raw).status_code == 413
    with monkeypatch.context() as m:
        m.setattr(parser, "MAX_INFLATED", 1000)
        assert upload(qa, "expanded.docx", raw).status_code == 413
    with monkeypatch.context() as m:
        m.setattr(parser, "MAX_BYTES", 1024)
        assert upload(qa, "oversize.pdf", b"z" * 100_000).status_code == 413
    assert upload(qa, "ratio.docx", rewrite(raw, "word/large.xml", b"x" * 2_000_000)).status_code == 413
    first = upload(qa, "one.docx", raw).json()["item"]
    monkeypatch.setattr(storage, "MAX_FILES", 1)
    assert upload(qa, "same.docx", raw).json()["duplicate"]
    assert upload(qa, "other.docx", docx("新")).status_code == 413
    assert read(qa).json()["items"] == [first]


def test_untrusted_storage_and_hardlinks_never_read(qa):
    path = qa.root / "a" / storage.DB
    path.write_bytes(b"not a catalog")
    assert read(qa).status_code == upload(qa, "x.docx", docx()).status_code == 503
    assert path.read_bytes() == b"not a catalog"
    os.link(path, qa.root / "b" / storage.DB)
    assert read(qa).status_code == 503


def search(qa, query, *, pid="a", auth=AUTH, **extra):
    return qa.client.post(URL + "/search", headers=auth, json={"project_id": pid, "query": query, **extra})


def test_search_is_explicit_scoped_bounded_and_read_only(qa, monkeypatch):
    assert search(qa, "规划", auth={}).status_code == 401
    assert search(qa, "规划", pid="b").status_code == 409
    assert search(qa, "规划", pid="../a").status_code == 422
    assert search(qa, "规划", use_model=True).status_code == 422
    for query in ("", "  ", "水\x00系", "水\n系", "内" * 65, 42, [], None):
        assert search(qa, query).status_code == 422
    assert search(qa, "字" * 2048).status_code == 413
    assert qa.client.post(URL + "/search", headers=AUTH, content=b"abc").status_code == 415
    assert search(qa, "规划").json() == {"project_id": "a", "hits": [], "more": False}
    assert not (qa.root / "a" / storage.DB).exists()
    monkeypatch.delenv("UD_SESSION_TOKEN")
    assert search(qa, "规划").status_code == 503


@pytest.mark.parametrize(
    ("name", "raw", "query", "unit", "value"),
    [
        ("规划.pdf", lambda: pdf([None, "水系图"]), "水系", 2, "水系图"),
        ("指标.docx", docx, "CAFé", 3, "保留中文与 café。"),
        ("汇报.pptx", pptx, "幻灯乙", 1, "幻灯乙"),
    ],
)
def test_search_immutable_source_units_utf8_and_restart(qa, name, raw, query, unit, value, monkeypatch):
    item = upload(qa, name, raw()).json()["item"]
    path = qa.root / "a" / storage.DB
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    monkeypatch.setattr(parser, "parse", lambda *a: pytest.fail("no reparsing originals"))
    receipt = search(qa, query)
    assert receipt.headers["cache-control"] == "no-store"
    result = receipt.json()
    assert result == {
        "project_id": "a",
        "hits": [
            {
                "material_id": item["id"],
                "sha256": item["sha256"],
                "number": unit,
                "start": 0,
                "end": len(value),
                "text": value,
            }
        ],
        "more": False,
    }
    qa.engine = spatial.SpatialEngineV2(qa.root)
    assert search(qa, query).json() == result
    assert not search(qa, ".*").json()["hits"]
    assert not search(qa, "幻灯乙幻灯甲").json()["hits"]
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before


def test_search_overlapping_slices_deduplicate_and_cap_without_splitting_unicode(qa):
    needle = "交" + "通" * 62 + "路"
    title = "😀" + "山" * 213 + needle + "田" * 6000
    item = upload(qa, "图则.docx", docx(title)).json()["item"]
    hits = search(qa, needle).json()["hits"]
    assert len(hits) == 1
    hit = hits[0]
    assert hit["material_id"] == item["id"] and hit["start"] == 192
    assert hit["text"] == title[hit["start"] : hit["end"]] and needle in hit["text"]
    # A single occurrence in the overlap must have only one citation.
    assert len(search(qa, "交通").json()["hits"]) == 1
    result = search(qa, "田").json()
    assert result["more"] and len(result["hits"]) == 20
    for part in result["hits"]:
        assert 0 < len(part["text"]) <= 256
        assert part["text"] == title[part["start"] : part["end"]]


def test_search_honors_project_boundary_and_ocr_even_with_identical_names(qa):
    first = upload(qa, "项目资料.docx", docx("北边的街区")).json()["item"]
    assert upload(qa, "别名.docx", docx(image=True)).json()["item"]["parse_status"] == "needs_ocr"
    assert search(qa, "北边").json()["hits"][0]["material_id"] == first["id"]
    switch(qa, "b")
    second = upload(qa, "项目资料.docx", docx("南边的街区"), pid="b").json()["item"]
    assert search(qa, "北边").status_code == 409
    assert not search(qa, "北边", pid="b").json()["hits"]
    assert search(qa, "街区", pid="b").json()["hits"][0]["material_id"] == second["id"]
    switch(qa, "a")
    assert not search(qa, "南边").json()["hits"]
    assert not search(qa, "别名").json()["hits"]


def test_search_corruption_or_wrong_owner_is_not_an_empty_result(qa, monkeypatch):
    upload(qa, "图则.docx", docx())
    path = str(qa.root / "a" / storage.DB)
    with duckdb.connect(path) as db:
        db.execute("UPDATE materials SET owner='b'")
    with monkeypatch.context() as m:
        m.setattr(storage, "_blocks", lambda *a: pytest.fail("ownership must precede extraction"))
        assert search(qa, "章").status_code == 503
    with duckdb.connect(path) as db:
        db.execute("UPDATE materials SET owner='a',blocks='[]'")
    assert search(qa, "章").status_code == 503


def test_search_changed_project_and_timeout_never_return_hits(qa, monkeypatch):
    upload(qa, "范围.docx", docx("搜索标记"))
    with monkeypatch.context() as m:
        m.setattr(storage, "SEARCH_SECONDS", 0)
        assert search(qa, "搜索标记").status_code == 504
    original = storage._blocks

    def switched(*args):
        blocks = original(*args)
        switch(qa, "b")
        return blocks

    monkeypatch.setattr(storage, "_blocks", switched)
    response = search(qa, "搜索标记")
    assert response.status_code == 409 and "搜索标记" not in response.text


@pytest.mark.parametrize("kind", ["docx", "pptx"])
def test_office_separators_keep_actual_source_positions(qa, kind):
    buf = io.BytesIO()
    if kind == "docx":
        doc = Document()
        doc.add_paragraph("")
        p = doc.add_paragraph()
        p.add_run("控").bold = True
        p.add_run("规18\t24\n36米")
        expected, incorrect = "控规18\t24\n36米", "182436米"
    else:
        doc = Presentation()
        doc.slides.add_slide(doc.slide_layouts[6])
        slide = doc.slides.add_slide(doc.slide_layouts[6])
        slide.shapes.add_textbox(0, 0, Inches(3), Inches(1)).text = "控规15\v36米"
        expected, incorrect = "控规15\n36米", "1536米"
    doc.save(buf)
    item = upload(qa, f"各项指标.{kind}", buf.getvalue()).json()["item"]
    assert search(qa, incorrect).json()["hits"] == []
    [hit] = search(qa, "36米").json()["hits"]
    [block] = read(qa, item=item["id"]).json()["blocks"]
    assert hit["number"] == block["number"] == 2
    assert hit["sha256"] == item["sha256"] and hit["material_id"] == item["id"]
    assert block["text"] == expected and expected[hit["start"]:hit["end"]] == hit["text"]


@pytest.mark.parametrize(
    "layout,text,y,size,status",
    [
        ("large", "1", 815, 11, "partial"),
        ("large", "1", 415, 11, "parsed"),
        ("large", "1", 815, 28, "parsed"),
        ("large", "2026", 815, 11, "parsed"),
        ("large", "Site plan 1", 815, 11, "parsed"),
        ("logo", "1", 815, 11, "parsed"),
        ("vector", "1", 815, 11, "parsed"),
    ],
)
def test_large_image_with_only_a_page_number_does_not_hide_real_text(qa, layout, text, y, size, status):
    with fitz.open() as doc:
        page = doc.new_page()
        if layout == "vector":
            page.draw_rect(fitz.Rect(20, 20, 565, 790))
        else:
            rect = fitz.Rect(20, 20, 565, 790) if layout == "large" else fitz.Rect(10, 10, 55, 55)
            page.insert_image(rect, stream=picture())
        page.insert_text((50, y), text, fontsize=size)
        raw = doc.tobytes()
    item = upload(qa, "图纸与页码.pdf", raw).json()["item"]
    assert item["parse_status"] == status and item["image_units"] == 0 and item["text_units"] == 1
    assert read(qa, item=item["id"]).json()["blocks"][0]["text"] == text
    assert search(qa, text).json()["hits"][0]["number"] == 1
