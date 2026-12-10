import os
from pathlib import Path


def project_root() -> Path:
    """Return the workspace root, honoring UD_WORKSPACE_ROOT when overlayed via hot-update."""
    env_root = os.environ.get("UD_WORKSPACE_ROOT", "").strip()
    if env_root:
        candidate = Path(env_root)
        if candidate.exists():
            return candidate.resolve()
    return Path(__file__).resolve().parents[2]


def resolve_path(path_str: str) -> Path:
    """Resolve an absolute/relative path against project root."""
    path = Path(path_str)
    if path.is_absolute():
        return path
    return project_root() / path
