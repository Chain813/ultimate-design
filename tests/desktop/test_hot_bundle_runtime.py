"""Exercise the packaged Python invocation without starting an HTTP server."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

import pytest

from tools import build_hot_bundle as builder

ROOT = Path(__file__).resolve().parents[2]


def _put(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _mock_workspace(root: Path, label: str) -> None:
    _put(root / "desktop/__init__.py", f"origin = {label!r}\n")
    _put(root / "src/__init__.py", f"origin = {label!r}\n")
    _put(root / "src/__version__.py", '__version__ = "7.3.2"\n')
    _put(root / "desktop/backend/__init__.py", "")
    # Uvicorn imports main before opening a listening socket. Terminate at that point.
    _put(
        root / "desktop/backend/main.py",
        "import desktop, src, src.base_only\n"
        "print('paths:', desktop.origin, src.origin, src.base_only.value, flush=True)\n"
        "raise SystemExit(0)\n",
    )


@pytest.mark.parametrize("case", ["active", "no-overlay", "other-port", "other-project", "other-launch", "incomplete"])
def test_hot_overlay_only_pins_the_desktop_sidecar(tmp_path: Path, monkeypatch, case: str) -> None:
    package = tmp_path / "patch-source"
    workspace = tmp_path / "resources/workspace"
    _mock_workspace(package, "patch")
    _mock_workspace(workspace, "base")
    _put(workspace / "src/base_only.py", 'value = "fallback"\n')
    _put(package / "dist/index.html", "<!doctype html>")
    monkeypatch.setattr(builder, "REPO_ROOT", package)
    monkeypatch.setattr(builder, "FRONTEND_DIST", package / "dist")
    archive, _ = builder.build_hot_bundle(
        bundle_version="7.3.5-hot.1", min_shell_version="7.3.2", release_tag="test",
        repo_slug="example/example", include_intro=False, notes="", out_dir=tmp_path / "out",
    )
    dest = tmp_path / "hot-bundles/versions/7.3.5-hot.1"
    with ZipFile(archive) as zf:
        hook = "workspace-patch/sitecustomize.py"
        assert zf.read(hook) == (ROOT / "tools/hot_bundle_runtime.py").read_bytes()
        for name in zf.namelist():
            if (case == "no-overlay" and name == hook) or (case == "incomplete" and name.endswith("/__version__.py")):
                continue
            zf.extract(name, dest)

    patch = dest / "workspace-patch"
    env = {
        **os.environ,
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONPATH": os.pathsep.join((str(patch), str(workspace))),
        "UD_WORKSPACE_ROOT": str(workspace if case != "other-project" else tmp_path),
        "UD_PORT": "55717" if case != "other-port" else "55718",
        "UD_PARENT_PID": str(os.getpid()),
    }
    env.pop("PYTHONHOME", None)
    exe = Path(sys.executable)
    if os.environ.get("UD_TEST_PACKAGED") == "1":
        exe = ROOT / "release/win-unpacked/resources/runtime/python/python.exe"
        assert exe.is_file()
    args = ["-m", "uvicorn", "desktop.backend.main:app", "--host", "127.0.0.1", "--port", "55717"]
    if case == "other-launch":
        args = ["-c", "import desktop.backend.main"]
    proc = subprocess.run([str(exe), *args], cwd=workspace, env=env, capture_output=True, text=True, timeout=20)
    assert proc.returncode == 0, proc.stderr
    assert "Error in sitecustomize" not in proc.stderr
    label = "patch" if case == "active" else "base"
    assert f"paths: {label} {label} fallback" in proc.stdout, proc.stdout
