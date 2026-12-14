"""Keep parallel desktop test workers from contending for one project database."""
import tempfile

import pytest


def pytest_configure(config):
    # Before importing the app: static output mounts and the DuckDB root must agree.
    if not hasattr(config, "workerinput"):
        return
    root = tempfile.TemporaryDirectory(prefix="ud-desktop-worker-", ignore_cleanup_errors=True)
    patch = pytest.MonkeyPatch()
    patch.setenv("UD_USER_DATA_DIR", root.name)
    config.add_cleanup(root.cleanup)
    config.add_cleanup(patch.undo)
