#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""UltimateDESIGN v7.0 Zero-Omission All-in-One Standalone Desktop Release Compiler.

Stages and compiles a 100% self-contained Windows desktop application & NSIS setup installer
that runs completely standalone and offline on a brand-new blank Windows PC:
  1. React 19 + TypeScript + MapLibre/Deck.GL + ECharts 5 (`resources/app.asar`, 0ms `app://` boot).
  2. Complete Backend & Domain Engines (`resources/workspace/{desktop/backend,src,native/rs_building_kernel/bin,native/ud_fast_gateway/bin,config,tools/drawings,SKILLS.md}`).
  3. Clean Core Spatial Data + Statutory RAG Knowledge Base + Pre-baked GeoParquet Cache
     (excludes 7.9 GB raw archives, excludes personal configs & `.env`, excludes `data/streetview/`
     since streetview uses BYOK user-supplied Baidu Map AK).
  4. Portable Isolated Python 3.13 Spatial Runtime (`resources/runtime/python/`) +
     Pre-installed Air-Gapped Offline DuckDB `spatial.duckdb_extension` (`resources/runtime/duckdb_extensions/`).
  5. Full `Program Files` Read-Only Permission Isolation (`UD_USER_DATA_DIR` -> `%APPDATA%\\UltimateDESIGN\\workspace`).

Usage:
    WinPython\\python\\python.exe tools/build_desktop_release.py --target all
    WinPython\\python\\python.exe tools/build_desktop_release.py --target dir
    WinPython\\python\\python.exe tools/build_desktop_release.py --target nsis
    WinPython\\python\\python.exe tools/build_desktop_release.py --target all --skip-runtime-sync
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path, PurePosixPath

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
from src.__version__ import __version__ as APP_VERSION
FRONTEND_DIR = REPO_ROOT / "desktop" / "frontend"
FRONTEND_DIST = FRONTEND_DIR / "dist"
ELECTRON_DIR = REPO_ROOT / "desktop" / "electron"
ELECTRON_EMBEDDED_DIST = ELECTRON_DIR / "frontend-dist"
BUNDLED_DIR = ELECTRON_DIR / "bundled"
BUNDLED_WORKSPACE = BUNDLED_DIR / "workspace"
BUNDLED_RUNTIME = BUNDLED_DIR / "runtime"
BUNDLED_LAUNCHER = BUNDLED_DIR / "launcher"
RELEASE_DIR = REPO_ROOT / "release"
ICON_ICO = ELECTRON_DIR / "build" / "icon.ico"

CORE_GIS_FILES = {
    "Boundary_Scope.geojson",
    "Building_Footprints.geojson",
    "Key_Plots_District.json",
    "landuse_clipped.geojson",
    "road_clipped.geojson",
    "rail_clipped.geojson",
}

EXCLUDED_CONFIG_FILES = {
    "student_info.json",
    "author.json",
    "project.yaml",
    "custom_site.json",
    ".env",
}

EXCLUDED_STATIC_FILES = {
    "buildings.geojson",          # duplicate of data/gis/Building_Footprints.geojson (32.87 MB)
    "building_shadows.geojson",   # retired in v7.0; replaced by Deck.GL GPU real-time SunLight (37.92 MB)
    "图册结构.docx",
    "演讲稿.docx",
}

from tools.runtime_pack import DESKTOP_RUNTIME_EXCLUDE_DIRS

PYTHON_EXCLUDE_DIRS = list(DESKTOP_RUNTIME_EXCLUDE_DIRS)


def _run(cmd: list[str], cwd: Path, env: dict[str, str] | None = None, check: bool = True) -> int:
    print(f"\n[BUILD] $ {' '.join(cmd)}")
    proc = subprocess.run(cmd, cwd=str(cwd), env=env or os.environ.copy(), check=False)
    if check and proc.returncode != 0:
        raise RuntimeError(f"Command failed (exit={proc.returncode}): {' '.join(cmd)}")
    return proc.returncode


def _robocopy(src: Path, dst: Path, exclude_dirs: list[str] | None = None, exclude_files: list[str] | None = None) -> None:
    """Fast multithreaded directory sync on Windows (falls back to shutil.copytree on POSIX)."""
    dst.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        cmd = [
            "robocopy",
            str(src),
            str(dst),
            "/MIR",
            "/MT:16",
            "/NFL",
            "/NDL",
            "/NJH",
            "/NJS",
            "/NP",
            "/R:1",
            "/W:1",
        ]
        if exclude_dirs:
            cmd += ["/XD", *exclude_dirs]
        if exclude_files:
            cmd += ["/XF", *exclude_files]
        proc = subprocess.run(cmd, check=False)
        # Robocopy exit codes 0-7 indicate success
        if proc.returncode >= 8:
            raise RuntimeError(f"Robocopy failed (exit={proc.returncode}) syncing {src} -> {dst}")
    else:
        if dst.exists():
            shutil.rmtree(dst)
        ignore = shutil.ignore_patterns(*(exclude_dirs or []), *(exclude_files or []))
        shutil.copytree(src, dst, ignore=ignore)


def build_frontend(skip: bool = False) -> None:
    if skip and (FRONTEND_DIST / "index.html").exists():
        print("[BUILD] Skipping frontend build (--skip-frontend), using existing dist/.")
        return
    pnpm = shutil.which("pnpm") or shutil.which("pnpm.cmd")
    if not pnpm:
        raise RuntimeError("未检测到 pnpm，无法构建前端静态资源。")
    _run([pnpm, "build"], cwd=FRONTEND_DIR)
    if not (FRONTEND_DIST / "index.html").exists():
        raise RuntimeError(f"前端构建完成但未找到 {FRONTEND_DIST / 'index.html'}")


def sync_frontend_into_electron() -> None:
    if ELECTRON_EMBEDDED_DIST.exists():
        shutil.rmtree(ELECTRON_EMBEDDED_DIST)
    shutil.copytree(FRONTEND_DIST, ELECTRON_EMBEDDED_DIST)
    print(f"[BUILD] Synced frontend dist -> {ELECTRON_EMBEDDED_DIST}")


def stage_standalone_workspace() -> None:
    """Stage clean zero-junk, zero-privacy-leak workspace into `desktop/electron/bundled/workspace`."""
    print("[BUILD] Staging self-contained workspace (excluding raw archives, .env & personal streetview)...")
    if BUNDLED_WORKSPACE.exists():
        shutil.rmtree(BUNDLED_WORKSPACE)
    BUNDLED_WORKSPACE.mkdir(parents=True, exist_ok=True)

    # 1. Backend & domain code
    (BUNDLED_WORKSPACE / "desktop").mkdir(parents=True, exist_ok=True)
    shutil.copy2(REPO_ROOT / "desktop" / "__init__.py", BUNDLED_WORKSPACE / "desktop" / "__init__.py")
    _robocopy(
        REPO_ROOT / "desktop" / "backend",
        BUNDLED_WORKSPACE / "desktop" / "backend",
        exclude_dirs=["__pycache__"],
        exclude_files=["*.pyc", "*.pyo"],
    )
    _robocopy(
        REPO_ROOT / "src",
        BUNDLED_WORKSPACE / "src",
        exclude_dirs=["__pycache__"],
        exclude_files=["*.pyc", "*.pyo"],
    )
    rs_kernel_bin_src = REPO_ROOT / "native" / "rs_building_kernel" / "bin"
    if rs_kernel_bin_src.exists():
        _robocopy(
            rs_kernel_bin_src,
            BUNDLED_WORKSPACE / "native" / "rs_building_kernel" / "bin",
            exclude_dirs=["target", "__pycache__"],
            exclude_files=["*.pdb", "*.exp", "*.lib"],
        )
    rs_gateway_bin_src = REPO_ROOT / "native" / "ud_fast_gateway" / "bin"
    if rs_gateway_bin_src.exists():
        _robocopy(
            rs_gateway_bin_src,
            BUNDLED_WORKSPACE / "native" / "ud_fast_gateway" / "bin",
            exclude_dirs=["target", "__pycache__"],
            exclude_files=["*.pdb", "*.exp", "*.lib"],
        )

    # 2. Safe config files only (zero personal student_info / .env)
    cfg_dst = BUNDLED_WORKSPACE / "config"
    cfg_dst.mkdir(parents=True, exist_ok=True)
    for f in (REPO_ROOT / "config").glob("*"):
        if f.is_file() and f.name not in EXCLUDED_CONFIG_FILES:
            shutil.copy2(f, cfg_dst / f.name)

    # 3. SKILLS.md + LICENSE + documentation platform + essential drawing tools
    for root_doc in ("SKILLS.md", "LICENSE"):
        if (REPO_ROOT / root_doc).exists():
            shutil.copy2(REPO_ROOT / root_doc, BUNDLED_WORKSPACE / root_doc)
    docs_dst = BUNDLED_WORKSPACE / "docs"
    docs_dst.mkdir(parents=True, exist_ok=True)
    for top_doc in ("README.md", "ROADMAP_AND_STATUS.md", "HARNESS_MODULES.md"):
        doc_path = REPO_ROOT / "docs" / top_doc
        if doc_path.exists():
            shutil.copy2(doc_path, docs_dst / top_doc)
    handover_src = REPO_ROOT / "docs" / "handover"
    if handover_src.exists():
        _robocopy(handover_src, docs_dst / "handover")
    practitioner_src = REPO_ROOT / "docs" / "practitioner"
    if practitioner_src.exists():
        _robocopy(practitioner_src, docs_dst / "practitioner")
    tools_dst = BUNDLED_WORKSPACE / "tools"
    tools_dst.mkdir(parents=True, exist_ok=True)
    if (REPO_ROOT / "tools" / "drawings").exists():
        _robocopy(
            REPO_ROOT / "tools" / "drawings",
            tools_dst / "drawings",
            exclude_dirs=["__pycache__"],
            exclude_files=["*.pyc"],
        )
    if (REPO_ROOT / "tools" / "dcc_bridges").exists():
        _robocopy(
            REPO_ROOT / "tools" / "dcc_bridges",
            tools_dst / "dcc_bridges",
            exclude_dirs=["__pycache__"],
            exclude_files=["*.pyc"],
        )
    for helper_name in ("__init__.py", "draw_scope_map.py", "generate_atlas_sheets.py"):
        hp = REPO_ROOT / "tools" / helper_name
        if hp.exists():
            shutil.copy2(hp, tools_dst / helper_name)

    # 4. Core GIS files (6 essential files only — skips 4.1 GB raw/ & backup/)
    gis_dst = BUNDLED_WORKSPACE / "data" / "gis"
    gis_dst.mkdir(parents=True, exist_ok=True)
    for name in CORE_GIS_FILES:
        src_f = REPO_ROOT / "data" / "gis" / name
        if src_f.exists():
            shutil.copy2(src_f, gis_dst / name)

    # 5. CSV tabular datasets & Global Statutory RAG Knowledge Base
    _robocopy(REPO_ROOT / "data" / "csv", BUNDLED_WORKSPACE / "data" / "csv")
    rag_src = REPO_ROOT / "data" / "rag_knowledge.json"
    if rag_src.exists():
        shutil.copy2(rag_src, BUNDLED_WORKSPACE / "data" / "rag_knowledge.json")

    # 6. Pre-baked GeoParquet cache (no pre-baked offline AI demo outputs)
    pq_src = REPO_ROOT / "data" / "projects" / "changchun_default" / "cache_geoparquet"
    if pq_src.exists():
        pq_dst = BUNDLED_WORKSPACE / "data" / "projects" / "changchun_default" / "cache_geoparquet"
        pq_dst.mkdir(parents=True, exist_ok=True)
        for pf in pq_src.glob("*.parquet"):
            shutil.copy2(pf, pq_dst / pf.name)

    # 7. Essential static files (water.geojson + flowcharts/previews; skips 3.8 GB atlas/exhibition boards & retired shadow GeoJSON)
    static_dst = BUNDLED_WORKSPACE / "static"
    static_dst.mkdir(parents=True, exist_ok=True)
    for f in (REPO_ROOT / "static").glob("*"):
        if f.is_file() and f.name not in EXCLUDED_STATIC_FILES:
            shutil.copy2(f, static_dst / f.name)

    # Note: `data/streetview/` is intentionally NOT bundled — users apply for their own Baidu Map AK (BYOK)
    # or mount a local streetview directory in Workbench 01 Stage 03.
    ws_mb = sum(f.stat().st_size for f in BUNDLED_WORKSPACE.rglob("*") if f.is_file()) / 1024 / 1024
    print(f"[BUILD] Staged standalone workspace: {ws_mb:.1f} MB (clean, zero personal data)")


def _resolve_python_runtime_dir(explicit_dir: str | None = None) -> Path:
    """Resolve portable Python runtime directory: --python-dir > WinPython/python > sys.base_prefix."""
    candidates: list[Path] = []
    if explicit_dir:
        candidates.append(Path(explicit_dir).expanduser().resolve())
    candidates.append(REPO_ROOT / "WinPython" / "python")
    candidates.append(Path(sys.base_prefix).resolve())

    for cand in candidates:
        if (cand / "python.exe").exists():
            return cand
    searched = ", ".join(str(c) for c in candidates)
    raise RuntimeError(f"未找到可用 Windows Python 运行时 (python.exe)，已探测路径: {searched}")


def stage_standalone_runtime(skip_sync: bool = False, python_dir: str | None = None) -> None:
    """Stage portable Python spatial runtime + air-gapped offline DuckDB spatial extension."""
    py_dst = BUNDLED_RUNTIME / "python"
    ext_dst = BUNDLED_RUNTIME / "duckdb_extensions"

    if skip_sync and (py_dst / "python.exe").exists() and any(ext_dst.rglob("spatial.duckdb_extension")):
        print("[BUILD] Reusing already staged runtime (--skip-runtime-sync).")
        return

    winpy_src = _resolve_python_runtime_dir(python_dir)
    print(f"[BUILD] Syncing portable Python spatial runtime from {winpy_src} (robocopy /MT:16)...")
    _robocopy(
        winpy_src,
        py_dst,
        exclude_dirs=PYTHON_EXCLUDE_DIRS,
        exclude_files=["*.pyc", "*.pyo", "*.pdb"],
    )

    # Remove host-specific editable install pointers so bundled resources/workspace resolves cleanly via PYTHONPATH
    site_pkgs = py_dst / "Lib" / "site-packages"
    if site_pkgs.exists():
        for pattern in ("*ultimatedesign*.pth", "__editable__*ultimatedesign*"):
            for stale in site_pkgs.glob(pattern):
                if stale.is_dir():
                    shutil.rmtree(stale, ignore_errors=True)
                else:
                    stale.unlink(missing_ok=True)

    # Ensure offline DuckDB spatial extension exists in ~/.duckdb/extensions before bundling
    duckdb_home_ext = Path.home() / ".duckdb" / "extensions"
    if not (duckdb_home_ext.exists() and any(duckdb_home_ext.rglob("spatial.duckdb_extension"))):
        print("[BUILD] Downloading DuckDB spatial extension for air-gapped bundling...")
        _run(
            [
                str(winpy_src / "python.exe"),
                "-c",
                "import duckdb; c = duckdb.connect(':memory:'); c.execute('INSTALL spatial'); c.close()",
            ],
            cwd=REPO_ROOT,
            check=False,
        )

    if duckdb_home_ext.exists() and any(duckdb_home_ext.rglob("spatial.duckdb_extension")):
        _robocopy(duckdb_home_ext, ext_dst)
        print(f"[BUILD] Bundled offline DuckDB spatial extension -> {ext_dst}")
    else:
        print("[WARN] Local ~/.duckdb/extensions/spatial.duckdb_extension not found; blank machine will need internet once.")

    rt_mb = sum(f.stat().st_size for f in BUNDLED_RUNTIME.rglob("*") if f.is_file()) / 1024 / 1024
    print(f"[BUILD] Staged standalone runtime + DuckDB spatial extension: {rt_mb:.1f} MB")


REQUIRED_RUNTIME_IMPORTS: tuple[str, ...] = (
    "duckdb",
    "fastapi",
    "pydantic",
    "geopandas",
    "pyarrow",
    "shapely",
    "pyproj",
    "numpy",
    "scipy",
    "matplotlib",
    "PIL",
    "yaml",
    "docx",
    "pptx",
    "ezdxf",
    "momepy",
    "ladybug",
    "pyswmm",
    "trimesh",
    "orjson",
    "httpx",
    "fitz",
    "jieba",
    "markitdown",
    "sklearn",
)

REQUIRED_WORKSPACE_FILES: tuple[str, ...] = (
    "desktop/backend/main.py",
    "tools/dcc_bridges/sketchup_bridge/ud_sketchup_bridge.rb",
    "tools/dcc_bridges/blender_addon/ud_blender_bridge.py",
    "docs/HARNESS_MODULES.md",
    "data/rag_knowledge.json",
)


def verify_staged_runtime_dependencies(
    py_exe: Path,
    workspace_dir: Path,
    *,
    required_imports: tuple[str, ...] = REQUIRED_RUNTIME_IMPORTS,
) -> None:
    """Fail fast if the staged Python runtime or workspace misses L0-L6 dependencies/assets."""
    if not py_exe.is_file():
        raise RuntimeError(f"Missing staged Python executable: {py_exe}")
    missing_assets = [rel for rel in REQUIRED_WORKSPACE_FILES if not (workspace_dir / rel).is_file()]
    if missing_assets:
        raise RuntimeError(f"Staged workspace missing required assets: {', '.join(missing_assets)}")

    probe = (
        "import importlib.util, json, sys; "
        f"mods = {list(required_imports)!r}; "
        "missing = [m for m in mods if importlib.util.find_spec(m) is None]; "
        "print(json.dumps({'missing': missing})); "
        "sys.exit(0 if not missing else 2)"
    )
    env = os.environ.copy()
    env["PYTHONNOUSERSITE"] = "1"
    env["PYTHONPATH"] = str(workspace_dir)
    proc = subprocess.run(
        [str(py_exe), "-c", probe],
        cwd=str(workspace_dir),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        detail = (proc.stdout or proc.stderr or "").strip()
        raise RuntimeError(
            f"Staged Python runtime ({py_exe}) is missing required L0-L6 packages: {detail}. "
            "Sync dependencies into the bundled Python environment (`pip install -e .` or `pip install -r requirements.lock.txt`) "
            "before building the standalone Windows installer."
        )

    catalog_probe = (
        "from desktop.backend.main import create_app; "
        "from markitdown import MarkItDown; "
        "from desktop.backend.harness_core.tool_packs import build_default_registry; "
        "assert create_app() is not None and MarkItDown is not None; "
        "base = build_default_registry(include_extensions=False); "
        "ext = build_default_registry(include_extensions=True); "
        "assert len(base.list_packs()) == 7 and len(base.list_tools()) == 37, (len(base.list_packs()), len(base.list_tools())); "
        "assert len(ext.list_packs()) == 15 and len(ext.list_tools()) == 88, (len(ext.list_packs()), len(ext.list_tools())); "
        "print('CATALOG_OK 7/37 15/88')"
    )
    cat_proc = subprocess.run(
        [str(py_exe), "-c", catalog_probe],
        cwd=str(workspace_dir),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if cat_proc.returncode != 0:
        detail = (cat_proc.stderr or cat_proc.stdout or "").strip()
        raise RuntimeError(f"Staged backend catalog verification failed: {detail}")
    print(f"[BUILD] Verified staged Python runtime ({len(required_imports)} core packages + 15/88 Harness catalog + DCC bridges)")


def stage_launcher_assets() -> None:
    """Stage permanent Rust stub launcher (`UltimateDESIGN.exe`) and `icon.ico` into `bundled/launcher/`."""
    if BUNDLED_LAUNCHER.exists():
        shutil.rmtree(BUNDLED_LAUNCHER)
    BUNDLED_LAUNCHER.mkdir(parents=True, exist_ok=True)
    launcher_bin = REPO_ROOT / "native" / "ud_launcher" / "bin" / "ud-launcher.exe"
    if launcher_bin.is_file():
        shutil.copy2(launcher_bin, BUNDLED_LAUNCHER / "UltimateDESIGN.exe")
    if ICON_ICO.is_file():
        shutil.copy2(ICON_ICO, BUNDLED_LAUNCHER / "icon.ico")
    print(f"[BUILD] Staged launcher assets -> {BUNDLED_LAUNCHER}")


def stage_slim_runtime_manifest(manifest_path: Path | None = None) -> Path:
    """Stage ONLY `runtime-manifest.json` into `bundled/runtime/` for fast slim installers (~160 MB)."""
    if BUNDLED_RUNTIME.exists():
        shutil.rmtree(BUNDLED_RUNTIME)
    BUNDLED_RUNTIME.mkdir(parents=True, exist_ok=True)
    dst = BUNDLED_RUNTIME / "runtime-manifest.json"

    if manifest_path is not None and manifest_path.is_file():
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        dst.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"[BUILD] Staged slim runtime manifest from {manifest_path} (runtimeId={data.get('runtimeId')})")
        return dst

    from tools.runtime_pack import check_runtime_live, compute_runtime_id

    runtime_id = compute_runtime_id(REPO_ROOT)
    live = check_runtime_live(runtime_id)
    if live is None:
        raise RuntimeError(
            f"Decoupled runtime pack {runtime_id} is not yet live on OSS/GitHub. "
            "Run `release.yml` with release_mode=runtime-only (or build & upload tools/runtime_pack.py) first, "
            "or pass --runtime-mode bundled to build an offline mega-bundle."
        )
    dst.write_text(json.dumps(live, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[BUILD] Staged live slim runtime manifest (runtimeId={runtime_id}, {live['bytes'] / 1024 / 1024:.1f} MB pack)")
    return dst


def verify_staged_workspace_assets(workspace_dir: Path) -> None:
    missing_assets = [rel for rel in REQUIRED_WORKSPACE_FILES if not (workspace_dir / rel).is_file()]
    if missing_assets:
        raise RuntimeError(f"Staged workspace missing required assets: {', '.join(missing_assets)}")
    print(f"[BUILD] Verified staged workspace assets ({len(REQUIRED_WORKSPACE_FILES)} critical files present)")


def run_electron_builder(target: str) -> None:
    eb_bin = ELECTRON_DIR / "node_modules" / ".bin" / ("electron-builder.cmd" if os.name == "nt" else "electron-builder")
    if not eb_bin.exists():
        raise RuntimeError(f"未检测到 electron-builder ({eb_bin})，请先在 desktop/electron 执行 npm install。")

    env = os.environ.copy()
    # Use domestic npmmirror acceleration locally, while letting GitHub Actions / CI pull from GitHub directly
    if not env.get("CI"):
        env.setdefault("ELECTRON_MIRROR", "https://npmmirror.com/mirrors/electron/")
        env.setdefault(
            "ELECTRON_BUILDER_BINARIES_MIRROR",
            "https://npmmirror.com/mirrors/electron-builder-binaries/",
        )

    target_args = {
        "dir": ["--win", "dir"],
        "nsis": ["--win", "nsis"],
        "all": ["--win", "dir", "nsis"],
    }[target]

    _run([str(eb_bin), *target_args], cwd=ELECTRON_DIR, env=env)


def verify_packaged_electron_shell(asar_path: Path, electron_dir: Path = ELECTRON_DIR) -> None:
    """Reject a distributable whose main/preload CJS module closure is incomplete."""
    import re
    import struct

    if not asar_path.is_file():
        raise RuntimeError(f"Missing Electron application archive: {asar_path}")
    with asar_path.open("rb") as archive:
        header = archive.read(16)
        if len(header) != 16:
            raise RuntimeError("Truncated Electron ASAR header")
        size_pickle, header_size, payload_size, json_size = struct.unpack("<IIII", header)
        if (size_pickle != 4 or payload_size + 4 != header_size
                or not 0 < json_size <= 2 * 1024 * 1024 or json_size + 4 > payload_size):
            raise RuntimeError("Unsafe or invalid Electron ASAR header")
        entries = json.loads(archive.read(json_size).decode("utf-8")).get("files", {})
    candidates = ["main.cjs", "preload.cjs"]
    seen: set[str] = set()
    while candidates:
        name = candidates.pop()
        if name in seen:
            continue
        seen.add(name)
        child = entries
        parts = name.split("/")
        for i, part in enumerate(parts):
            node = child.get(part)
            if not node or (i + 1 == len(parts) and "size" not in node):
                raise RuntimeError(f"Electron ASAR is missing required module: {name}")
            child = node.get("files", {})
        source_bytes = (electron_dir / name).read_bytes()
        try:
            with asar_path.open("rb") as archive:
                archive.seek(8 + header_size + int(node["offset"]))
                actual = archive.read(len(source_bytes))
            if node["size"] != len(source_bytes) or actual != source_bytes:
                raise ValueError("missing or stale payload")
        except (KeyError, TypeError, ValueError) as exc:
            raise RuntimeError(f"Electron ASAR content is not the built source: {name}") from exc
        source = source_bytes.decode("utf-8")
        base = PurePosixPath(name).parent
        for spec in re.findall(r"""require\(\s*["'](\./[^"']+\.cjs)["']\s*\)""", source):
            candidate = base / spec[2:]
            if ".." in candidate.parts:
                raise RuntimeError(f"Unexpected module path in preload/main: {candidate}")
            candidates.append(candidate.as_posix())
    print(f"[BUILD] Electron ASAR entrypoint/dependency closure verified ({len(seen)} modules)")


def create_windows_shortcut(target_exe: Path, shortcut_path: Path, icon_path: Path) -> None:
    if os.name != "nt" or not target_exe.exists():
        return
    ps_script = (
        f'$ws = New-Object -ComObject WScript.Shell; '
        f'$sc = $ws.CreateShortcut("{shortcut_path}"); '
        f'$sc.TargetPath = "{target_exe}"; '
        f'$sc.WorkingDirectory = "{target_exe.parent}"; '
        f'$sc.Description = "UltimateDESIGN v{APP_VERSION} 原生桌面工作站 (全离线零依赖独立版)"; '
    )
    if icon_path.exists():
        ps_script += f'$sc.IconLocation = "{icon_path},0"; '
    ps_script += "$sc.Save()"
    subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
        check=False,
    )
    if shortcut_path.exists():
        print(f"[BUILD] Created native Windows shortcut: {shortcut_path}")


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
    parser = argparse.ArgumentParser(description=f"UltimateDESIGN v{APP_VERSION} Zero-Omission Desktop Release Compiler")
    parser.add_argument(
        "--target",
        choices=["dir", "nsis", "all"],
        default="all",
        help="打包目标: dir (独立可执行目录), nsis (全离线 Windows 安装向导), all (两者同时产出)",
    )
    parser.add_argument(
        "--skip-frontend",
        action="store_true",
        help="跳过前端构建，直接复用现有 desktop/frontend/dist",
    )
    parser.add_argument(
        "--skip-runtime-sync",
        action="store_true",
        help="复用已同步的 desktop/electron/bundled/runtime",
    )
    parser.add_argument(
        "--runtime-mode",
        choices=["cas", "slim", "bundled"],
        default="bundled",
        help="运行时打包模式: cas (5层 Zstd-19 极速无 NSIS 目录构建), slim (轻量化 NSIS) 或 bundled (全离线合体包)",
    )
    parser.add_argument(
        "--runtime-manifest",
        default="",
        help="slim 模式下指定本地 runtime-manifest.json 路径（留空则自动按当前 requirements.lock.txt 从北京 OSS 拉取）",
    )
    parser.add_argument(
        "--python-dir",
        default=None,
        help="可选：显式指定待内嵌的 Windows Python 根目录（默认优先 WinPython/python，回退 sys.base_prefix）",
    )
    args = parser.parse_args()

    print("=" * 74)
    print(f"  UltimateDESIGN v{APP_VERSION} Desktop Release Compiler (runtime_mode={args.runtime_mode})")
    print("=" * 74)

    build_frontend(skip=args.skip_frontend)
    sync_frontend_into_electron()
    stage_standalone_workspace()
    stage_launcher_assets()
    if args.runtime_mode in {"cas", "slim"}:
        stage_slim_runtime_manifest(Path(args.runtime_manifest).resolve() if args.runtime_manifest else None)
        verify_staged_workspace_assets(BUNDLED_WORKSPACE)
    else:
        stage_standalone_runtime(skip_sync=args.skip_runtime_sync, python_dir=args.python_dir)
        verify_staged_runtime_dependencies(BUNDLED_RUNTIME / "python" / "python.exe", BUNDLED_WORKSPACE)
    effective_target = "dir" if args.runtime_mode == "cas" else args.target
    run_electron_builder(effective_target)

    unpacked_exe = RELEASE_DIR / "win-unpacked" / "UltimateDESIGN.exe"
    if args.target in {"dir", "all"} and not unpacked_exe.is_file():
        raise RuntimeError("No unpacked Windows executable from packager")
    if unpacked_exe.exists():
        verify_packaged_electron_shell(unpacked_exe.parent / "resources" / "app.asar")
        create_windows_shortcut(unpacked_exe, REPO_ROOT / "UltimateDESIGN.lnk", ICON_ICO)

    print("\n" + "=" * 74)
    print(f"  [SUCCESS] UltimateDESIGN v{APP_VERSION} Zero-Omission Standalone Artifacts:")
    if unpacked_exe.exists():
        print(f"   - 独立免安装可执行程序: {unpacked_exe} ({unpacked_exe.stat().st_size / 1024 / 1024:.1f} MB)")
    for setup_exe in sorted(RELEASE_DIR.glob("UltimateDESIGN-Setup-*.exe")):
        print(f"   - 全离线零依赖 Windows 安装包: {setup_exe} ({setup_exe.stat().st_size / 1024 / 1024:.1f} MB)")
    root_lnk = REPO_ROOT / "UltimateDESIGN.lnk"
    if root_lnk.exists():
        print(f"   - 根目录快捷入口: {root_lnk}")
    print("=" * 74)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
