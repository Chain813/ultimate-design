"""Unit tests for Gemini image settings persistence and Google API key secret scanning."""

from __future__ import annotations

from pathlib import Path

from src.config import user_settings
from tools.secret_scan import scan_directory


def test_default_settings_include_gemini_image_fields() -> None:
    assert user_settings.DEFAULT_SETTINGS["IMAGE_PROVIDER"] == "auto"
    assert user_settings.DEFAULT_SETTINGS["GEMINI_API_KEY"] == ""
    assert (
        user_settings.DEFAULT_SETTINGS["GEMINI_API_BASE_URL"]
        == "https://generativelanguage.googleapis.com"
    )
    assert (
        user_settings.DEFAULT_SETTINGS["GEMINI_IMAGE_MODEL"]
        == "gemini-nano-banana-2.1"
    )


def test_save_and_load_gemini_settings_isolated(tmp_path: Path, monkeypatch) -> None:
    cfg_dir = tmp_path / ".ultimatedesign"
    cfg_file = cfg_dir / "config.json"
    monkeypatch.setattr(user_settings, "SETTINGS_DIR", cfg_dir)
    monkeypatch.setattr(user_settings, "SETTINGS_FILE", cfg_file)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    ok = user_settings.save_user_settings(
        {
            "IMAGE_PROVIDER": "gemini",
            "GEMINI_API_KEY": "sk-test-gemini-secret-value",
            "GEMINI_API_BASE_URL": "https://my-gemini-proxy.example.com",
            "GEMINI_IMAGE_MODEL": "gemini-3-pro-image",
        }
    )
    assert ok is True
    loaded = user_settings.load_user_settings()
    assert loaded["IMAGE_PROVIDER"] == "gemini"
    assert loaded["GEMINI_API_KEY"] == "sk-test-gemini-secret-value"
    assert loaded["GEMINI_API_BASE_URL"] == "https://my-gemini-proxy.example.com"
    assert loaded["GEMINI_IMAGE_MODEL"] == "gemini-3-pro-image"


def test_secret_scan_detects_bare_google_api_key_and_allows_placeholder(tmp_path: Path) -> None:
    # Build synthetic 39-char AIzaSy token dynamically so test file itself has no literal secret
    fake_google_key = "AIzaSy" + ("B7k9Qm2Xp4Lw8Vz1Rn5Tc3Yh6Jd0Fg2" + "KL")
    assert len(fake_google_key) == 39

    leaked = tmp_path / "leaked_note.md"
    leaked.write_text(f"Here is a bare key: {fake_google_key}\n", encoding="utf-8")

    safe_doc = tmp_path / "safe_doc.md"
    safe_doc.write_text("Example placeholder: AIzaSyx_YOUR_GEMINI_API_KEY\n", encoding="utf-8")

    findings = scan_directory(tmp_path, include_docs=True)
    flagged_files = {rel for rel, _, _ in findings}
    assert "leaked_note.md" in flagged_files
    assert "safe_doc.md" not in flagged_files
