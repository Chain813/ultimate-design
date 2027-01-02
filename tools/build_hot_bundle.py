#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build lightweight delta hot-update bundle (.zip) and hot-update-manifest.json.

Produces a compact (~4-6 MB by default, excluding static 80 MB `intro/` media)
hot-patch archive containing:
  - `hot-bundle-meta.json` (version, minShellVersion, build metadata)
  - `frontend-dist/` (Vite React SPA bundle)
  - `workspace-patch/` (`desktop/backend`, `src`, `config` non-secret templates, `tools/drawings`, `native/rs_building_kernel/bin`, `native/ud_fast_gateway/bin`)

Pass `--include-intro` only when intro plates/videos themselves were updated.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import zipfile

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import src.__version__ as _version_mod  # noqa: E402
from tools.sign_manifest import DEFAULT_KEY_ENV, sign_manifest_file  # noqa: E402

APP_VERSION = _version_mod.__version__
MIN_SHELL_VERSION = getattr(_version_mod, "MIN_SHELL_VERSION", "7.4.0")

FRONTEND_DIST = REPO_ROOT / "desktop" / "frontend" / "dist"
RELEASE_DIR = REPO_ROOT / "release"
DEFAULT_CN_RELEASE_BASE_URL = "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases"
EXCLUDED_CONFIG_FILES = {"student_info.json", "author.json", "project.yaml", "custom_site.json", ".env", ".env.local"}
EXCLUDED_DIR_NAMES = {"__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache"}
EXCLUDED_FILE_NAMES = {".env", ".env.local"}
EXCLUDED_SUFFIXES = {".pyc", ".pyo", ".pdb", ".exp", ".lib"}


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def _git_short_sha() -> str:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(REPO_ROOT),
            stderr=subprocess.DEVNULL,
            text=True,
        )
        return out.strip()
    except Exception:
        return "unknown"


def _add_directory(
    zf: zipfile.ZipFile,
    src_dir: Path,
    arc_prefix: str,
    exclude_subpaths: tuple[str, ...] = (),
) -> int:
    count = 0
    if not src_dir.exists():
        return count
    for root, dirs, files in os.walk(src_dir):
        dirs[:] = [d for d in sorted(dirs) if d not in EXCLUDED_DIR_NAMES]
        root_path = Path(root)
        rel_dir = root_path.relative_to(src_dir).as_posix()
        if rel_dir != "." and any(
            rel_dir == prefix or rel_dir.startswith(f"{prefix}/")
            for prefix in exclude_subpaths
        ):
            dirs[:] = []
            continue
        for name in sorted(files):
            if name in EXCLUDED_FILE_NAMES:
                continue
            file_path = root_path / name
            if file_path.suffix.lower() in EXCLUDED_SUFFIXES:
                continue
            rel_file = file_path.relative_to(src_dir).as_posix()
            if any(
                rel_file == prefix or rel_file.startswith(f"{prefix}/")
                for prefix in exclude_subpaths
            ):
                continue
            arc_name = f"{arc_prefix}/{rel_file}"
            zf.write(file_path, arc_name, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
            count += 1
    return count


def build_hot_bundle(
    *,
    bundle_version: str,
    min_shell_version: str,
    release_tag: str,
    repo_slug: str,
    include_intro: bool,
    notes: str,
    out_dir: Path,
    download_base_url: str = DEFAULT_CN_RELEASE_BASE_URL,
    fallback_download_base_url: str = "",
    installer_path: Path | None = None,
    installer_sha256: str = "",
    installer_bytes: int = 0,
    require_signature: bool = False,
) -> tuple[Path, Path]:
    if not (FRONTEND_DIST / "index.html").exists():
        raise RuntimeError(
            f"Missing built frontend at {FRONTEND_DIST / 'index.html'}. Run frontend build first."
        )

    out_dir.mkdir(parents=True, exist_ok=True)
    safe_ver = bundle_version.lstrip("v").replace("/", "_")
    zip_name = f"UltimateDESIGN-HotUpdate-{safe_ver}.zip"
    zip_path = out_dir / zip_name
    manifest_path = out_dir / "hot-update-manifest.json"
    built_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    commit = _git_short_sha()

    meta = {
        "schemaVersion": 1,
        "appVersion": APP_VERSION,
        "bundleVersion": bundle_version,
        "minShellVersion": min_shell_version,
        "includeIntro": include_intro,
        "gitCommit": commit,
        "builtAt": built_at,
        "notes": notes,
    }

    total_files = 0
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        zf.writestr("hot-bundle-meta.json", json.dumps(meta, ensure_ascii=False, indent=2))
        exclude_intro = () if include_intro else ("intro",)
        total_files += _add_directory(zf, FRONTEND_DIST, "frontend-dist", exclude_subpaths=exclude_intro)

        # Workspace Python overlay: backend routers, core engines, drawing tools, prebuilt Rust DLL, config templates
        if (REPO_ROOT / "desktop" / "__init__.py").exists():
            zf.write(REPO_ROOT / "desktop" / "__init__.py", "workspace-patch/desktop/__init__.py")
            total_files += 1
        # Old shells put the installed workspace before the overlay when running uvicorn.
        zf.write(Path(__file__).with_name("hot_bundle_runtime.py"), "workspace-patch/sitecustomize.py")
        total_files += 1
        total_files += _add_directory(zf, REPO_ROOT / "desktop" / "backend", "workspace-patch/desktop/backend")
        total_files += _add_directory(zf, REPO_ROOT / "src", "workspace-patch/src")
        total_files += _add_directory(zf, REPO_ROOT / "tools" / "drawings", "workspace-patch/tools/drawings")
        total_files += _add_directory(zf, REPO_ROOT / "tools" / "dcc_bridges", "workspace-patch/tools/dcc_bridges")
        total_files += _add_directory(
            zf,
            REPO_ROOT / "native" / "rs_building_kernel" / "bin",
            "workspace-patch/native/rs_building_kernel/bin",
            exclude_subpaths=("target",),
        )
        total_files += _add_directory(
            zf,
            REPO_ROOT / "native" / "ud_fast_gateway" / "bin",
            "workspace-patch/native/ud_fast_gateway/bin",
            exclude_subpaths=("target",),
        )

        cfg_dir = REPO_ROOT / "config"
        if cfg_dir.exists():
            for cfg_file in sorted(cfg_dir.glob("*")):
                if cfg_file.is_file() and cfg_file.name not in EXCLUDED_CONFIG_FILES:
                    zf.write(cfg_file, f"workspace-patch/config/{cfg_file.name}")
                    total_files += 1

    sha256 = _sha256_file(zip_path)
    byte_size = zip_path.stat().st_size
    tag_or_ver = release_tag or f"v{APP_VERSION}"
    github_dl = f"https://github.com/{repo_slug}/releases/download/{tag_or_ver}"

    raw_primary = str(download_base_url or "").strip().rstrip("/")
    if not raw_primary or raw_primary.lower() == "github":
        primary_dl = github_dl
    elif raw_primary.endswith(f"/{tag_or_ver}"):
        primary_dl = raw_primary
    else:
        primary_dl = f"{raw_primary}/{tag_or_ver}"

    raw_fallback = str(fallback_download_base_url or "").strip().rstrip("/")
    if not raw_fallback:
        fallback_dl = github_dl
    elif raw_fallback.endswith(f"/{tag_or_ver}"):
        fallback_dl = raw_fallback
    else:
        fallback_dl = f"{raw_fallback}/{tag_or_ver}"

    installer_name = f"UltimateDESIGN-Setup-{APP_VERSION}-x64.exe"
    hot_primary = f"{primary_dl}/{zip_name}"
    hot_fallback = f"{fallback_dl}/{zip_name}"
    inst_primary = f"{primary_dl}/{installer_name}"
    inst_fallback = f"{fallback_dl}/{installer_name}"

    hot_mirrors = [hot_fallback] if hot_fallback != hot_primary else []
    inst_mirrors = [inst_fallback] if inst_fallback != inst_primary else []

    inst_sha = str(installer_sha256 or "").strip().lower()
    inst_size = int(installer_bytes or 0)
    if installer_path is not None and installer_path.is_file():
        inst_sha = _sha256_file(installer_path)
        inst_size = installer_path.stat().st_size

    manifest = {
        "schemaVersion": 1,
        "version": APP_VERSION,
        "bundleVersion": bundle_version,
        "minShellVersion": min_shell_version,
        "releaseTag": tag_or_ver,
        "publishedAt": built_at,
        "gitCommit": commit,
        "includeIntro": include_intro,
        "notes": notes,
        "hotBundleUrl": hot_primary,
        "hotBundleMirrors": hot_mirrors,
        "hotBundleSha256": sha256,
        "hotBundleBytes": byte_size,
        "installerUrl": inst_primary,
        "installerMirrors": inst_mirrors,
    }
    if inst_sha:
        manifest["installerSha256"] = inst_sha
    if inst_size > 0:
        manifest["installerBytes"] = inst_size
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if os.environ.get(DEFAULT_KEY_ENV, "").strip() or require_signature:
        sig_path = sign_manifest_file(manifest_path, key_env=DEFAULT_KEY_ENV)
        print(f"[HOT-BUNDLE] Signed manifest -> {sig_path}")

    print(
        f"[HOT-BUNDLE] Built {zip_path} ({byte_size / 1024 / 1024:.2f} MB, {total_files} files, sha256={sha256[:12]}...)"
    )
    print(f"[HOT-BUNDLE] Wrote manifest {manifest_path}")
    return zip_path, manifest_path


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
    parser = argparse.ArgumentParser(description="Build UltimateDESIGN lightweight hot-update zip + manifest")
    parser.add_argument(
        "--bundle-version",
        "--version",
        dest="bundle_version",
        default=APP_VERSION,
        help="Version label advertised in hot-update-manifest.json",
    )
    parser.add_argument(
        "--min-shell-version",
        default=MIN_SHELL_VERSION,
        help="Minimum Electron shell version compatible with this bundle",
    )
    parser.add_argument("--release-tag", default="", help="GitHub Release tag for download URLs")
    parser.add_argument("--repo", default="Chain813/ultimate-design", help="GitHub owner/repo slug")
    parser.add_argument(
        "--download-base-url",
        default=DEFAULT_CN_RELEASE_BASE_URL,
        help="Primary download root URL (default: Aliyun Beijing OSS domestic mirror; pass 'github' for GitHub primary)",
    )
    parser.add_argument(
        "--fallback-download-base-url",
        default="",
        help="Optional fallback download root URL (defaults to GitHub Releases)",
    )
    parser.add_argument("--include-intro", action="store_true", help="Include desktop/frontend/dist/intro media in the hot-update zip")
    parser.add_argument("--installer-path", default="", help="Optional path to Windows NSIS installer .exe to stamp installerSha256/installerBytes")
    parser.add_argument("--installer-sha256", default="", help="Optional explicit installer SHA-256 hex digest")
    parser.add_argument("--installer-bytes", type=int, default=0, help="Optional explicit installer size in bytes")
    parser.add_argument("--notes", default="", help="Human-readable release notes for the hot update")
    parser.add_argument("--out-dir", default=str(RELEASE_DIR), help="Output directory")
    parser.add_argument(
        "--require-signature",
        action="store_true",
        help="Fail if UD_UPDATE_SIGNING_KEY is missing instead of skipping .sig generation",
    )
    args = parser.parse_args()

    build_hot_bundle(
        bundle_version=args.bundle_version,
        min_shell_version=args.min_shell_version,
        release_tag=args.release_tag,
        repo_slug=args.repo,
        include_intro=bool(args.include_intro),
        notes=args.notes,
        out_dir=Path(args.out_dir),
        download_base_url=args.download_base_url,
        fallback_download_base_url=args.fallback_download_base_url,
        installer_path=Path(args.installer_path).resolve() if args.installer_path else None,
        installer_sha256=args.installer_sha256,
        installer_bytes=args.installer_bytes,
        require_signature=bool(args.require_signature),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
