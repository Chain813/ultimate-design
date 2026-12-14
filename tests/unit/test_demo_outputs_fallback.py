"""Verify pre-baked offline demo outputs have been permanently removed and never pollute StageDataBus."""

from pathlib import Path

from src.workflow import stage_data_bus as bus

ROOT = Path(__file__).resolve().parents[2]
DEMO_JSON = ROOT / "data" / "projects" / "changchun_default" / "demo_outputs.json"


def test_demo_outputs_json_permanently_removed():
    assert not DEMO_JSON.exists()
    assert bus.load_demo_outputs() == {}


def test_load_stage_output_never_injects_offline_demo_ai_text(monkeypatch):
    fake_bus: dict = {}
    monkeypatch.setattr(bus, "_bus", lambda: fake_bus)
    monkeypatch.setattr("src.engines.llm_engine.is_llm_configured", lambda: False)

    for stage, key in (
        ("04", "diagnosis_report"),
        ("05", "diagnosis_report"),
        ("06", "design_concept"),
        ("07", "strategy_matrix"),
        ("08", "spatial_structure"),
        ("09", "traffic_system"),
        ("12", "design_guideline"),
    ):
        assert bus.load_stage_output(stage, key) is None


def test_live_stage_bus_returns_saved_outputs(monkeypatch):
    fake_bus = {"04_diagnosis_report": "自定义实时诊断报告"}
    monkeypatch.setattr(bus, "_bus", lambda: fake_bus)

    assert bus.load_stage_output("04", "diagnosis_report") == "自定义实时诊断报告"
