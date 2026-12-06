"""Verify Changchun offline demo outputs load safely without leaking into custom student sites."""

import json
import re
from pathlib import Path

from src.workflow import stage_data_bus as bus

ROOT = Path(__file__).resolve().parents[2]
DEMO_JSON = ROOT / "data" / "projects" / "changchun_default" / "demo_outputs.json"


def test_demo_outputs_json_is_sanitized_and_complete():
    assert DEMO_JSON.exists()
    raw = DEMO_JSON.read_text(encoding="utf-8")
    assert not re.search(r"23902|[A-Za-z]:\\|file:///|错误：未配置", raw)
    data = json.loads(raw)
    for req_key in ("01_project_info", "04_diagnosis_report", "06_design_concept", "07_negotiation_result", "12_guideline_summary"):
        assert req_key in data and data[req_key]


def test_load_stage_output_uses_demo_outputs_for_changchun_without_key(monkeypatch):
    fake_bus: dict = {}
    monkeypatch.setattr(bus, "_bus", lambda: fake_bus)
    monkeypatch.setattr("src.engines.llm_engine.is_llm_configured", lambda: False)
    monkeypatch.setattr(bus, "_is_changchun_default_active", lambda: True)

    val = bus.load_stage_output("04", "diagnosis_report")
    assert isinstance(val, str) and "长春" in val


def test_load_stage_output_never_leaks_changchun_demo_into_other_projects(monkeypatch):
    fake_bus: dict = {}
    monkeypatch.setattr(bus, "_bus", lambda: fake_bus)
    monkeypatch.setattr("src.engines.llm_engine.is_llm_configured", lambda: False)
    monkeypatch.setattr(bus, "_is_changchun_default_active", lambda: False)

    val = bus.load_stage_output("04", "diagnosis_report")
    assert val is None or "伪满皇宫" not in str(val)


def test_live_stage_bus_takes_priority_over_demo_outputs(monkeypatch):
    fake_bus = {"04_diagnosis_report": "自定义实时诊断报告"}
    monkeypatch.setattr(bus, "_bus", lambda: fake_bus)
    monkeypatch.setattr("src.engines.llm_engine.is_llm_configured", lambda: False)
    monkeypatch.setattr(bus, "_is_changchun_default_active", lambda: True)

    assert bus.load_stage_output("04", "diagnosis_report") == "自定义实时诊断报告"
