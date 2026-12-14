"""Bundled only as workspace-patch/sitecustomize.py, never installed into Python.

The 7.3.2 shell runs `python -m uvicorn` with cwd at the packaged workspace.
Both -m and uvicorn insert cwd before PYTHONPATH. Pin just this application's
two top-level packages before that happens, retaining legacy-only submodules.
"""


def _load_hot_packages() -> None:
    import os
    import sys

    # Ignore shells, tools, other Python apps and other sidecar invocation styles.
    port = os.environ.get("UD_PORT", "")
    parent = os.environ.get("UD_PARENT_PID", "")
    if not port.isdecimal() or not parent.isdecimal() or not os.environ.get("UD_WORKSPACE_ROOT"):
        return
    expected = ["-m", "uvicorn", "desktop.backend.main:app", "--host", "127.0.0.1", "--port", port]
    if getattr(sys, "orig_argv", [])[1:] != expected:
        return

    from importlib import import_module
    from importlib.util import find_spec
    from pathlib import Path

    patch = Path(__file__).resolve().parent
    if (
        patch.name != "workspace-patch"
        or patch.parent.parent.name != "versions"
        or patch.parent.parent.parent.name != "hot-bundles"
        or not (patch.parent / "hot-bundle-meta.json").is_file()
    ):
        return
    workspace = Path(os.environ["UD_WORKSPACE_ROOT"]).resolve()
    paths = os.environ.get("PYTHONPATH", "").split(os.pathsep)
    if (
        len(paths) != 2
        or Path(paths[0]).resolve() != patch
        or Path(paths[1]).resolve() != workspace
        or workspace != Path.cwd().resolve()
        or workspace == patch
        or not (workspace / "desktop/backend/main.py").is_file()
        or not (patch / "desktop/backend/main.py").is_file()
        or not (patch / "src/__version__.py").is_file()
    ):
        return

    # Never redirect arbitrary imports, edit sys.path or replace a loaded package.
    for name in ("desktop", "src"):
        spec = find_spec(name)
        if not spec or not spec.origin or Path(spec.origin).resolve() != patch / name / "__init__.py":
            return
    for name in ("desktop", "src"):
        package = import_module(name)
        legacy = workspace / name
        if legacy.is_dir():
            package.__path__.append(str(legacy))


if __name__ == "sitecustomize":
    _load_hot_packages()
