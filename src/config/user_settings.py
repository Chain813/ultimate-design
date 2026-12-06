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


def load_user_settings() -> dict:
    """Load settings from the local JSON config file, creating defaults if missing."""
    if not SETTINGS_DIR.exists():
        with contextlib.suppress(Exception):
            SETTINGS_DIR.mkdir(parents=True, exist_ok=True)

    settings = DEFAULT_SETTINGS.copy()
    if SETTINGS_FILE.exists():
        try:
            with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    settings.update(data)
        except Exception:
            pass

    # Backport keys to environment variables for dotenv/getenv compatibility
    if settings.get("DEEPSEEK_API_KEY"):
        os.environ["DEEPSEEK_API_KEY"] = settings["DEEPSEEK_API_KEY"]
    if settings.get("GEMINI_API_KEY") and "GEMINI_API_KEY" not in os.environ:
        os.environ["GEMINI_API_KEY"] = settings["GEMINI_API_KEY"]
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

        return True
    except Exception:
        return False


def get_effective_setting(key: str, fallback_value: str = "") -> str:
    """Get setting value, prioritizing env variables/user settings, then fallback."""
    # Check env var first
    if key in os.environ:
        return os.environ[key]

    # Load from user settings file
    settings = load_user_settings()
    return settings.get(key, fallback_value)
