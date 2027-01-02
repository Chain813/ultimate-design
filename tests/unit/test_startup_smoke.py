"""Tests for tools/startup_smoke.py."""

from tools.startup_smoke import TARGETS, main


def test_targets_cover_desktop_backend_and_exclude_legacy_streamlit():
    assert "run_desktop.py" in TARGETS
    assert "desktop/backend/main.py" in TARGETS
    assert "desktop/backend/harness_core/agent_loop.py" in TARGETS
    assert "desktop/backend/routers/delivery_skills.py" in TARGETS
    assert not any(t == "app.py" or t.startswith(("pages/", "src/stages/", "src/ui/")) for t in TARGETS)
    assert len(TARGETS) == 14


def test_main_returns_zero():
    assert main() == 0
