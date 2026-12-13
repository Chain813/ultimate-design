"""Unit tests for Gemini image settings persistence and Google API key secret scanning."""

from __future__ import annotations

import os
from pathlib import Path

from src.config import user_settings
from tools.secret_scan import scan_directory


def _isolate_gemini_env(monkeypatch) -> None:
    """Ensure Gemini env vars start unset and are cleanly undone on test teardown."""
    for key in ("GEMINI_API_KEY", "GEMINI_API_BASE_URL", "GEMINI_IMAGE_MODEL", "IMAGE_PROVIDER"):
        monkeypatch.setenv(key, "")
        monkeypatch.delenv(key, raising=False)


def test_default_settings_include_gemini_image_fields() -> None:
    assert user_settings.DEFAULT_SETTINGS["IMAGE_PROVIDER"] == "auto"
    assert user_settings.DEFAULT_SETTINGS["GEMINI_API_KEY"] == ""
    assert (
        user_settings.DEFAULT_SETTINGS["GEMINI_API_BASE_URL"]
        == "https://generativelanguage.googleapis.com"
    )
    assert (
        user_settings.DEFAULT_SETTINGS["GEMINI_IMAGE_MODEL"]
        == "gemini-nano-banana-3"
    )


def test_save_and_load_gemini_settings_isolated(tmp_path: Path, monkeypatch) -> None:
    cfg_dir = tmp_path / ".ultimatedesign"
    cfg_file = cfg_dir / "config.json"
    monkeypatch.setattr(user_settings, "SETTINGS_DIR", cfg_dir)
    monkeypatch.setattr(user_settings, "SETTINGS_FILE", cfg_file)
    _isolate_gemini_env(monkeypatch)

    ok = user_settings.save_user_settings(
        {
            "IMAGE_PROVIDER": "gemini",
            "GEMINI_API_KEY": "sk-test-gemini-secret-value",
            "GEMINI_API_BASE_URL": "https://my-gemini-proxy.example.com",
            "GEMINI_IMAGE_MODEL": "gemini-3.1-flash-lite-image",
        }
    )
    assert ok is True
    assert os.environ.get("IMAGE_PROVIDER") == "gemini"
    assert os.environ.get("GEMINI_API_BASE_URL") == "https://my-gemini-proxy.example.com"
    assert os.environ.get("GEMINI_IMAGE_MODEL") == "gemini-3.1-flash-lite-image"

    loaded = user_settings.load_user_settings()
    assert loaded["IMAGE_PROVIDER"] == "gemini"
    assert loaded["GEMINI_API_KEY"] == "sk-test-gemini-secret-value"
    assert loaded["GEMINI_API_BASE_URL"] == "https://my-gemini-proxy.example.com"
    assert loaded["GEMINI_IMAGE_MODEL"] == "gemini-3.1-flash-lite-image"


def test_saved_custom_gemini_base_url_beats_default_env_from_dotenv(tmp_path: Path, monkeypatch) -> None:
    cfg_dir = tmp_path / ".ultimatedesign"
    cfg_file = cfg_dir / "config.json"
    monkeypatch.setattr(user_settings, "SETTINGS_DIR", cfg_dir)
    monkeypatch.setattr(user_settings, "SETTINGS_FILE", cfg_file)
    _isolate_gemini_env(monkeypatch)

    assert user_settings.save_user_settings(
        {
            "IMAGE_PROVIDER": "gemini",
            "GEMINI_API_KEY": "sk-test-saved-key-0001",
            "GEMINI_API_BASE_URL": "https://relay.example.xyz",
            "GEMINI_IMAGE_MODEL": "gemini-3.1-flash-lite-image",
        }
    )

    # Simulate app restart where load_dotenv() populates defaults/placeholders from .env
    monkeypatch.setenv("GEMINI_API_BASE_URL", "https://generativelanguage.googleapis.com")
    monkeypatch.setenv("GEMINI_IMAGE_MODEL", "gemini-nano-banana-3")
    monkeypatch.setenv("IMAGE_PROVIDER", "auto")
    monkeypatch.setenv("GEMINI_API_KEY", "YOUR_GEMINI_API_KEY")

    assert user_settings.get_effective_setting("GEMINI_API_BASE_URL") == "https://relay.example.xyz"
    assert user_settings.get_effective_setting("GEMINI_IMAGE_MODEL") == "gemini-3.1-flash-lite-image"
    assert user_settings.get_effective_setting("IMAGE_PROVIDER") == "gemini"
    assert user_settings.get_effective_setting("GEMINI_API_KEY") == "sk-test-saved-key-0001"

    # Explicit non-default env override must still take precedence
    monkeypatch.setenv("GEMINI_API_BASE_URL", "https://override-env.example.org")
    assert user_settings.get_effective_setting("GEMINI_API_BASE_URL") == "https://override-env.example.org"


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


def test_secret_scan_detects_bare_relay_key_and_allows_placeholder(tmp_path: Path) -> None:
    # Build synthetic 40-char ud_live_<32hex> token dynamically so test file itself has no literal secret
    fake_relay_key = "ud_live_" + ("a1b2c3d4" * 4)
    assert len(fake_relay_key) == 40

    leaked = tmp_path / "leaked_relay.txt"
    leaked.write_text(f"relay token: {fake_relay_key}\n", encoding="utf-8")

    safe_doc = tmp_path / "safe_relay.md"
    safe_doc.write_text(
        'Use your key like ud_live_your_key_here or api_key = "ud_live_example_123456" or ud_live_placeholder_val\n',
        encoding="utf-8",
    )

    findings = scan_directory(tmp_path, include_docs=True)
    flagged_files = {rel for rel, _, _ in findings}
    assert "leaked_relay.txt" in flagged_files
    assert "safe_relay.md" not in flagged_files
