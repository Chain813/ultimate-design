"""User settings manager for storing keys and API URLs in the user's home directory.

Prevents credentials leakage and persists configurations across installations.
"""

import contextlib
import json
import os
from pathlib import Path

SETTINGS_DIR = Path.home() / ".ultimatedesign"
SETTINGS_FILE = SETTINGS_DIR / "config.json"

DEFAULT_SETTINGS = {
    "DEEPSEEK_API_KEY": "",
    "SD_WEBUI_URL": "http://127.0.0.1:7860",
    "LLM_API_URL": "https://api.deepseek.com/chat/completions",
    "LLM_MODEL": "",
    "OLLAMA_URL": "http://localhost:11434",
    "IMAGE_PROVIDER": "auto",
    "GEMINI_API_KEY": "",
    "GEMINI_API_BASE_URL": "https://generativelanguage.googleapis.com",
    "GEMINI_IMAGE_MODEL": "gemini-nano-banana-2.1",
    "BAIDU_MAP_AK": "",
    "STREETVIEW_DIR": "",
    "STUDENT_NAME": "",
    "STUDENT_ID": "",
    "STUDENT_SCHOOL": "",
    "STUDENT_MAJOR": "城乡规划",
    "COURSE_NAME": "城市更新与城市设计课程作业",
}


_USER_PREF_ENV_KEYS = ("GEMINI_API_BASE_URL", "GEMINI_IMAGE_MODEL", "IMAGE_PROVIDER")
_PLACEHOLDER_SECRET_KEYS = ("DEEPSEEK_API_KEY", "GEMINI_API_KEY", "BAIDU_MAP_AK")


def _load_raw_user_settings() -> dict:
    """Read raw key-values explicitly persisted in config.json without default fallbacks."""
    if not SETTINGS_FILE.exists():
        return {}
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def _is_default_or_placeholder_env(key: str, env_val: str) -> bool:
    """Return True when an env var carries an empty value, a .env template placeholder, or an image default."""
    cleaned = str(env_val or "").strip()
    if not cleaned:
        return True
    if key in _PLACEHOLDER_SECRET_KEYS and cleaned.upper().startswith("YOUR_"):
        return True
    if key == "GEMINI_API_BASE_URL":
        return cleaned.rstrip("/") == DEFAULT_SETTINGS["GEMINI_API_BASE_URL"].rstrip("/")
    if key in ("GEMINI_IMAGE_MODEL", "IMAGE_PROVIDER"):
        return cleaned == DEFAULT_SETTINGS[key]
    return False


def load_user_settings() -> dict:
    """Load settings from the local JSON config file, creating defaults if missing."""
    if not SETTINGS_DIR.exists():
        with contextlib.suppress(Exception):
            SETTINGS_DIR.mkdir(parents=True, exist_ok=True)

    settings = DEFAULT_SETTINGS.copy()
    raw_data = _load_raw_user_settings()
    if raw_data:
        settings.update(raw_data)

    # Backport keys to environment variables for dotenv/getenv compatibility
    if settings.get("DEEPSEEK_API_KEY"):
        os.environ["DEEPSEEK_API_KEY"] = settings["DEEPSEEK_API_KEY"]
    gemini_key = str(settings.get("GEMINI_API_KEY", "") or "").strip()
    if (
        gemini_key
        and not gemini_key.upper().startswith("YOUR_")
        and (
            "GEMINI_API_KEY" not in os.environ
            or _is_default_or_placeholder_env("GEMINI_API_KEY", os.environ.get("GEMINI_API_KEY", ""))
        )
    ):
        os.environ["GEMINI_API_KEY"] = gemini_key
    if settings.get("BAIDU_MAP_AK"):
        os.environ["BAIDU_MAP_AK"] = settings["BAIDU_MAP_AK"]
    if settings.get("LLM_MODEL") and "UD_LLM_MODEL" not in os.environ:
        os.environ["UD_LLM_MODEL"] = settings["LLM_MODEL"]

    return settings


def save_user_settings(settings: dict) -> bool:
    """Save user settings to the local JSON config file."""
    if not SETTINGS_DIR.exists():
        try:
            SETTINGS_DIR.mkdir(parents=True, exist_ok=True)
        except Exception:
            return False

    try:
        # Filter settings to only known keys
        to_save = {}
        for k in DEFAULT_SETTINGS:
            to_save[k] = settings.get(k, DEFAULT_SETTINGS[k])

        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(to_save, f, indent=4, ensure_ascii=False)

        # Update current environment variable
        if to_save.get("DEEPSEEK_API_KEY"):
            os.environ["DEEPSEEK_API_KEY"] = to_save["DEEPSEEK_API_KEY"]
        elif "DEEPSEEK_API_KEY" in os.environ:
            del os.environ["DEEPSEEK_API_KEY"]

        if to_save.get("GEMINI_API_KEY"):
            os.environ["GEMINI_API_KEY"] = to_save["GEMINI_API_KEY"]
        elif "GEMINI_API_KEY" in os.environ:
            del os.environ["GEMINI_API_KEY"]

        for env_key in _USER_PREF_ENV_KEYS:
            val = str(to_save.get(env_key, "") or "").strip()
            if val:
                os.environ[env_key] = val
            elif env_key in os.environ:
                del os.environ[env_key]

        return True
    except Exception:
        return False


def get_effective_setting(key: str, fallback_value: str = "") -> str:
    """Get setting value, prioritizing explicit env overrides while letting saved config.json beat default/placeholder env values."""
    # Check env var first
    if key in os.environ:
        env_val = os.environ[key]
        if key in (*_USER_PREF_ENV_KEYS, "GEMINI_API_KEY"):
            if not _is_default_or_placeholder_env(key, env_val):
                return env_val
            raw_saved = _load_raw_user_settings()
            saved_val = str(raw_saved.get(key, "") or "").strip()
            if saved_val and not (
                key == "GEMINI_API_KEY"
                and (saved_val.upper().startswith("YOUR_") or "****" in saved_val)
            ):
                return saved_val
            return env_val or DEFAULT_SETTINGS.get(key, fallback_value)
        return env_val

    # Load from user settings file
    settings = load_user_settings()
    return settings.get(key, fallback_value)
