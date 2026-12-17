"""R1 entry-gate tests use user-asserted sources, never demo substitution."""
import pytest
from fastapi import HTTPException

from desktop.backend.routers.harness_r1 import SurveyRequest, _survey_scope


BOUNDARY = {
    "type": "Polygon",
    "coordinates": [[[104.01,30.65],[104.02,30.65],[104.02,30.66],[104.01,30.65]]],
}

BODY = dict(project_id="test-project", project_version=2, boundary_revision="a"*32)


def test_missing_survey_leaves_empty_unknown_inputs():
    scope = _survey_scope(SurveyRequest(**BODY), BOUNDARY)
    assert scope["boundary"] == BOUNDARY
    assert scope["walk_network"] == {"nodes": [], "edges": [], "barriers": []}
    assert scope["candidates"] == []
    assert scope["crs"] == "EPSG:4326"


def test_user_cannot_replace_authoritative_boundary():
    with pytest.raises(HTTPException) as exc:
        _survey_scope(SurveyRequest(**BODY, survey_confirmed=True, survey={"boundary": BOUNDARY}), BOUNDARY)
    assert exc.value.status_code == 422


def test_provenance_id_must_resolve():
    with pytest.raises(HTTPException) as exc:
        _survey_scope(SurveyRequest(**BODY, survey_confirmed=True, survey={
            "source_manifest": [{"ref":"good","label":"fixture source","date":"2026-12-17"}],
            "origins": [{"ref":"pt","node_ref":"n0","population":0,"evidence_refs":["unknown"]}],
        }), BOUNDARY)
    assert exc.value.status_code == 422


def test_zero_population_and_exact_sources_preserve():
    scope = _survey_scope(SurveyRequest(**BODY, survey_confirmed=True, survey={
        "source_manifest": [{"ref":"obs","label":"fixture source","date":"2026-12-17"}],
        "origins": [{"ref":"pt","node_ref":"n0","population":0,"evidence_refs":["obs"]}],
    }), BOUNDARY)
    assert scope["origins"][0]["population"] == 0
    assert scope["source_manifest"][0]["ref"] == "obs"


def test_scope_digest_changes_by_input_and_boundary_version():
    def make(version):
        return _survey_scope(SurveyRequest(**(BODY | {"project_version":version})), BOUNDARY)
    assert make(1)["scope_ref"] != make(2)["scope_ref"]


def test_envelope_does_not_consent_implicitly():
    with pytest.raises(HTTPException) as exc:
        _survey_scope(SurveyRequest(**BODY, survey={"source_manifest":[]}), BOUNDARY)
    assert exc.value.status_code == 422

def test_renderer_receipt_does_not_duplicate_origin_samples_or_include_survey():
    from desktop.backend.routers.harness_r1 import _public
    sample = {"ref": "field-test", "status": "covered"}
    result = {"scope": {"source_manifest": [{"label": "Only local facts"}]},
              "variants": {"A": {"receipt": {"baseline": {"origins": [sample]},
                                             "metrics": {"origins": [sample], "coverage": {"unknown": 0}}}}},
              "comparability": {"baseline": {"origins": [sample]}, "alternatives": {"A": {"origins": [sample]}}}}
    view = _public(result)
    assert "scope" not in view and "origins" not in str(view)
    assert view["variants"]["A"]["receipt"]["metrics"]["coverage"]["unknown"] == 0
    assert result["variants"]["A"]["receipt"]["metrics"]["origins"] == [sample]

def test_archive_uses_durable_project_inputs_not_cold_ram_counter(monkeypatch):
    from desktop.backend.routers import harness_r1 as api

    class ColdEngine:
        def get_project_viewport(self, project_id):
            return {"fit_source": "boundary", "fit_revision": "a" * 32}

        def get_project_version(self, project_id):
            return 1

    scope = _survey_scope(SurveyRequest(**BODY), BOUNDARY)
    current = "c" * 64
    record = {"scope": scope, "stamp": {
        **BODY, "project_input_digest": current, "input_digest": api._fingerprint(scope),
        "rule_set_id": api.RULE_SET,
    }}
    monkeypatch.setattr(api, "_project_input_digest", lambda *_: current)
    api._assert_archive(ColdEngine(), "test-project", record)
    current = "d" * 64
    with pytest.raises(HTTPException) as exc:
        api._assert_archive(ColdEngine(), "test-project", record)
    assert exc.value.status_code == 409


def test_archive_rejects_changed_survey_even_when_primary_gis_is_unchanged(monkeypatch):
    from desktop.backend.routers import harness_r1 as api

    class Engine:
        def get_project_viewport(self, project_id):
            return {"fit_source": "boundary", "fit_revision": "a" * 32}

    scope = _survey_scope(SurveyRequest(**BODY), BOUNDARY)
    record = {"scope": scope, "stamp": {
        **BODY, "project_input_digest": "c"*64, "input_digest": api._fingerprint(scope),
        "rule_set_id": api.RULE_SET,
    }}
    monkeypatch.setattr(api, "_project_input_digest", lambda *_: "c"*64)
    scope["profile"] = {"time": "21:30"}
    with pytest.raises(HTTPException) as exc:
        api._assert_archive(Engine(), "test-project", record)
    assert exc.value.status_code == 409