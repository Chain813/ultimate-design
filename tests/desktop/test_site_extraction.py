"""Legacy quick extracts: use only synthetic bytes, an empty registry and an in-memory stage spy."""
import io
import sys
from types import SimpleNamespace

from docx import Document
from fastapi import FastAPI
from fastapi.testclient import TestClient
import pymupdf
import pytest

from desktop.backend.routers import site_assets as assets
from src.core import spatial_engine_v2 as spatial
from src.core.runtime_adapter import bind_project, get_bound_project_id

URL = "/api/v1/assets/markitdown"
AUTH = {"X-UD-Token": "fixture"}


@pytest.fixture()
def qa(tmp_path, monkeypatch):
    monkeypatch.setenv("UD_SESSION_TOKEN", "fixture")
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path))
    root = tmp_path / "projects"
    engine = spatial.SpatialEngineV2(root)
    registry = engine._ensure_registry()
    for key in ("a", "b"):
        (root / key).mkdir()
        registry["projects"][key] = {"project_id": key}
    registry["active_project_id"] = "a"
    engine._write_registry(registry)
    monkeypatch.setattr(spatial, "get_spatial_engine_v2", lambda: engine)
    q = SimpleNamespace(writes=[], rag=[], registry=registry, root=root, engine=engine)
    monkeypatch.setattr(assets, "load_stage_output", lambda *_: [])
    monkeypatch.setattr(assets, "save_stage_output", lambda *args: q.writes.append((get_bound_project_id(), *args)))

    def forbidden(*args, **kwargs):
        pytest.fail("No actual services, accounts, GIS or stage storage")

    monkeypatch.setattr(spatial.SpatialEngineV2, "_get_connection", forbidden)
    monkeypatch.setattr("requests.sessions.Session.request", forbidden)
    q.rag_spy = SimpleNamespace(
        _custom_rag_path=lambda: root / "a" / "custom_rag_knowledge.json",
        add_custom_document=lambda *args: q.rag.append(get_bound_project_id()) or 1,
    )
    monkeypatch.setitem(sys.modules, "src.engines.rag_engine", q.rag_spy)
    app = FastAPI()

    @app.middleware("http")
    async def project(request, call_next):
        # As in production, this remains bound to A even if the registry switches mid-conversion.
        with bind_project("a"):
            return await call_next(request)

    app.include_router(assets.router)
    with TestClient(app) as q.client:
        yield q


def post(q, **fields):
    return q.client.post(URL, headers=AUTH, json={"project_id": "a", **fields})


def upload(q, name, raw, pid="a"):
    return q.client.post(URL, headers=AUTH, data={"project_id": pid},
                         files={"file": (name, raw, "application/octet-stream")})


def pdf(text):
    with pymupdf.open() as doc:
        page = doc.new_page()
        if text:
            page.insert_text((40, 60), text, fontname="china-s")
        return doc.tobytes()


def word(text):
    doc = Document()
    doc.add_paragraph(text)
    data = io.BytesIO()
    doc.save(data)
    return data.getvalue()


@pytest.mark.parametrize("kind", ["pdf", "docx"])
def test_original_text_and_only_literal_keywords(qa, kind):
    sample = "口袋公园规划"
    raw = pdf(sample) if kind == "pdf" else word(sample)
    r = upload(qa, "合成." + kind, raw)
    assert r.status_code == 200
    result = r.json()
    assert result["markdown"].strip() == sample and result["keywords"] == ["口袋公园"]
    assert result["project_id"] == "a" and result["parse_status"] == "parsed"
    assert result["rag_chunks_added"] == 0 and not qa.rag
    assert [(p, s, k) for p, s, k, _ in qa.writes] == [("a", "02", "extraction_res"), ("a", "02", "extracted_docs")]


@pytest.mark.parametrize("kind", ["bad_pdf", "blank_pdf", "bad_docx", "empty_docx", "invalid_txt", "empty_txt"])
def test_unreadable_or_empty_never_writes(qa, kind):
    content = {"blank_pdf": lambda: pdf(""), "empty_docx": lambda: word(""), "empty_txt": lambda: b"  "}.get(kind)
    raw = content() if content else b"\x00\xff\xfeBROKEN"
    r = upload(qa, "bad." + kind.split("_")[-1], raw)
    assert r.status_code == 422 and "BROKEN" not in r.text
    assert not qa.writes and not qa.rag


def test_auth_identity_before_conversion_or_any_write(qa, monkeypatch):
    monkeypatch.setattr(assets, "_convert_file_to_markdown", lambda *_: pytest.fail("must not parse"))
    assert qa.client.post(URL, json={"text": "fixture"}).status_code in (401, 403)
    assert qa.client.post(URL, headers=AUTH, json={"text": "x"}).status_code == 422
    assert post(qa, project_id="", text="x").status_code == 422
    assert post(qa, project_id="b", text="x", ingest_to_rag=True).status_code == 409
    assert upload(qa, "example.md", b"valid", "b").status_code == 409
    assert not qa.writes and not qa.rag


def test_switch_during_read_is_rechecked_despite_bound_middleware(qa, monkeypatch):
    convert = assets._convert_file_to_markdown

    def switch(*args):
        result = convert(*args)
        qa.registry["active_project_id"] = "b"
        qa.engine._write_registry(qa.registry)
        return result

    monkeypatch.setattr(assets, "_convert_file_to_markdown", switch)
    assert upload(qa, "synthetic.txt", b"hello").status_code == 409
    assert not qa.writes and not qa.rag


def test_synthetic_local_selection_inline_and_rag_opt_in_only(qa, tmp_path):
    path = tmp_path / "synthetic.md"
    path.write_text("utf8 文本", encoding="utf8")
    assert post(qa, file_path=str(path)).json()["markdown"] == "utf8 文本"
    assert post(qa, text="  ").status_code == 422
    assert post(qa, text="not a planning metric", ingest_to_rag="false").json()["keywords"] == []
    assert not qa.rag
    assert post(qa, text="explicit fixture", ingest_to_rag=True).json()["rag_chunks_added"] == 1
    assert qa.rag == ["a"]
    before = len(qa.writes)
    qa.rag_spy._custom_rag_path = lambda: qa.root / "b" / "custom_rag_knowledge.json"
    assert post(qa, text="foreign fixture", ingest_to_rag=True).status_code == 409
    assert qa.rag == ["a"] and len(qa.writes) == before
