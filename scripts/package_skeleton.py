"""
ultimateDESIGN 代码骨架与学生交接仓库导出工具。

支持两种模式：
1. 默认模式（CI Release 骨架 ZIP）：读取 .gitignore 并输出 ultimate_design_skeleton.zip
2. 学生交接白名单模式（--student --out-dir <path>）：
   严格白名单拷贝，保留 .github/ CI 与核心示范数据，剔除一切隐私、个人配置、
   知网论文与大体积原始数据，导出后自动执行严格密钥/隐私路径门禁与体量校验。
"""

from __future__ import annotations

import argparse
import fnmatch
import os
import shutil
import sys
import zipfile
from pathlib import Path

# 定义默认忽略的目录和文件（用于传统 ZIP 骨架模式）
FORCE_IGNORE_PATTERNS = [
    ".git",
    ".git/*",
    ".github",
    ".github/*",
    ".idea",
    ".idea/*",
    ".venv",
    ".venv/*",
    "venv",
    "venv/*",
    "__pycache__",
    "**/__pycache__/*",
    ".pytest_cache",
    ".pytest_cache/*",
    ".ruff_cache",
    ".ruff_cache/*",
    ".claude",
    ".claude/*",
    ".gemini",
    ".gemini/*",
    "logs",
    "logs/*",
    "output",
    "output/*",
    "scratch",
    "scratch/*",
    ".env",
    ".env.local",
    ".runtime-packages",
    ".runtime-packages/*",
    ".superpowers",
    ".superpowers/*",
    "*.zip",
    "*.rar",
    "*.tar.gz",
    "*.docx",
    "*.pptx",
    "*.pdf",
]

FILE_SIZE_LIMIT_BYTES = 10 * 1024 * 1024  # 10MB (for skeleton ZIP placeholders)

# ── Student Handover Whitelist (`--student`) ──────────────────────────────────

STUDENT_ROOT_FILES = {
    ".editorconfig",
    ".env.example",
    ".gitattributes",
    ".gitignore",
    ".pre-commit-config.yaml",
    "CHANGELOG.md",
    "CONTRIBUTING.md",
    "LICENSE",
    "README.md",
    "README_EN.md",
    "SECURITY.md",
    "SKILLS.md",
    "app.py",
    "pyproject.toml",
    "requirements.lock.txt",
    "run_desktop.py",
    "start.bat",
}

STUDENT_ALLOWED_TOP_DIRS = {
    ".github",
    ".streamlit",
    "assets",
    "config",
    "data",
    "desktop",
    "docs",
    "pages",
    "scripts",
    "src",
    "static",
    "tests",
    "tools",
}

STUDENT_FORBIDDEN_DIR_NAMES = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    ".claude",
    ".gemini",
    ".idea",
    ".vscode",
    ".codegraph",
    ".superpowers",
    ".worktrees",
    "node_modules",
    "bundled",
    "frontend-dist",
    "realesrgan-ncnn-vulkan",
    "WinPython",
    "release",
}

STUDENT_FORBIDDEN_REL_PREFIXES = (
    "data/raw/",
    "data/raw_images/",
    "data/streetview/",
    "data/template_assets/",
    "data/gis/raw/",
    "data/gis/backup/",
    "desktop/frontend/dist/",
    "docs/essays/",
    "docs/academic/",
    "docs/planning_materials/",
    "docs/regulations/",
    "docs/example/",
    "docs/superpowers/",
    "static/atlas/",
    "static/atlas_enhanced/",
    "static/exhibition_boards/",
    "static/extracted_images/",
    "static/extracted_pptx_images/",
    "static/project_video/",
    "static/附件/",
    "tools/video_generator/output/",
)

STUDENT_FORBIDDEN_EXACT = {
    ".env",
    ".env.local",
    "AUDIT.md",
    "config/project.yaml",
    "config/student_info.json",
    "config/author.json",
    "assets/default_cover.jpg",
    "docs/STAGE2_DATA_QUALITY_REPORT.md",
    "docs/image_preview.md",
    "data/precomputed_metrics.json",
    "static/buildings.geojson",
    "static/building_shadows.geojson",
    "static/assets/generated_base/satellite_cropped.png",
    "static/atlas_structure.csv",
    "static/atlas_structure.md",
    "static/atlas_structure.xlsx",
    "tools/template.doc",
    "tools/template_large.doc",
    "tools/template_extracted.txt",
}

STUDENT_FORBIDDEN_SUFFIXES = (
    ".pyc",
    ".pyo",
    ".log",
    ".tmp",
    ".bak",
    ".lnk",
    ".pdf",
    ".docx",
    ".doc",
    ".pptx",
    ".zip",
    ".rar",
    ".duckdb",
    ".duckdb.wal",
    ".gcj02_backup",
    ".resolved",
    ".tsbuildinfo",
)

STUDENT_ARCHIVE_ALLOWLIST = {
    "tools/archive/__init__.py",
    "tools/archive/local_draft_loader.py",
}


def _is_student_file_allowed(rel_posix: str) -> bool:
    """Strict whitelist predicate for clean student repo export."""
    parts = rel_posix.split("/")
    if not parts:
        return False

    if len(parts) == 1:
        return parts[0] in STUDENT_ROOT_FILES

    top = parts[0]
    if top not in STUDENT_ALLOWED_TOP_DIRS:
        return False

    if any(p in STUDENT_FORBIDDEN_DIR_NAMES for p in parts):
        return False

    if rel_posix in STUDENT_FORBIDDEN_EXACT:
        return False

    if any(rel_posix.startswith(pref) for pref in STUDENT_FORBIDDEN_REL_PREFIXES):
        return False

    if rel_posix.startswith("tools/archive/") and rel_posix not in STUDENT_ARCHIVE_ALLOWLIST:
        return False

    if rel_posix.startswith(".streamlit/") and rel_posix != ".streamlit/config.toml":
        return False

    if rel_posix.startswith("data/projects/"):
        allowed_demo = (
            rel_posix == "data/projects/changchun_default/demo_outputs.json"
            or (
                rel_posix.startswith("data/projects/changchun_default/cache_geoparquet/")
                and rel_posix.endswith(".parquet")
            )
        )
        if not allowed_demo:
            return False

    lower = rel_posix.lower()
    if any(lower.endswith(sfx) for sfx in STUDENT_FORBIDDEN_SUFFIXES):
        return False

    return True


def export_student_repo(
    root_path: Path,
    out_dir: Path,
    *,
    max_total_mb: float = 200.0,
    max_file_mb: float = 50.0,
    run_secret_gate: bool = True,
) -> dict:
    """Export a clean student-ready repository snapshot with security & size gates."""
    root_path = root_path.resolve()
    out_dir = out_dir.resolve()
    if out_dir == root_path or root_path in out_dir.parents:
        raise ValueError(f"Output directory must be outside source repository: {out_dir}")

    if out_dir.exists():
        # Preserve .git inside out_dir if updating an existing checkout, clean everything else
        for item in list(out_dir.iterdir()):
            if item.name == ".git":
                continue
            if item.is_dir():
                shutil.rmtree(item)
            else:
                item.unlink()
    else:
        out_dir.mkdir(parents=True, exist_ok=True)

    copied_files = 0
    total_bytes = 0
    largest_file = ("", 0)

    for dirpath, dirnames, filenames in os.walk(root_path):
        rel_dir = Path(dirpath).relative_to(root_path)
        rel_dir_posix = "" if str(rel_dir) == "." else rel_dir.as_posix()

        # Fast directory pruning
        pruned: list[str] = []
        for d in dirnames:
            if d in STUDENT_FORBIDDEN_DIR_NAMES:
                continue
            cand = f"{rel_dir_posix}/{d}" if rel_dir_posix else d
            if not rel_dir_posix and d not in STUDENT_ALLOWED_TOP_DIRS:
                continue
            if any((cand + "/").startswith(pref) for pref in STUDENT_FORBIDDEN_REL_PREFIXES):
                continue
            pruned.append(d)
        dirnames[:] = pruned

        for fname in filenames:
            rel_posix = f"{rel_dir_posix}/{fname}" if rel_dir_posix else fname
            if not _is_student_file_allowed(rel_posix):
                continue
            src_file = Path(dirpath) / fname
            dst_file = out_dir / rel_posix
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, dst_file)
            fsize = dst_file.stat().st_size
            copied_files += 1
            total_bytes += fsize
            if fsize > largest_file[1]:
                largest_file = (rel_posix, fsize)

    total_mb = round(total_bytes / (1024 * 1024), 2)
    largest_mb = round(largest_file[1] / (1024 * 1024), 2)

    if total_mb > max_total_mb:
        raise RuntimeError(f"Student repo size gate failed: {total_mb:.2f} MB > {max_total_mb:.1f} MB")
    if largest_mb > max_file_mb:
        raise RuntimeError(
            f"Single-file size gate failed: {largest_file[0]} ({largest_mb:.2f} MB > {max_file_mb:.1f} MB)"
        )

    if run_secret_gate:
        repo_root = Path(__file__).resolve().parents[1]
        if str(repo_root) not in sys.path:
            sys.path.insert(0, str(repo_root))
        from tools.secret_scan import scan_directory

        findings = scan_directory(out_dir, include_docs=True, check_personal_paths=True)
        if findings:
            details = "; ".join(f"[{reason}] {rel}:{ln}" for rel, ln, reason in findings[:10])
            raise RuntimeError(f"Student repo security gate failed ({len(findings)} findings): {details}")

    return {
        "out_dir": str(out_dir),
        "file_count": copied_files,
        "total_mb": total_mb,
        "largest_file": largest_file[0],
        "largest_mb": largest_mb,
    }


def load_gitignore_rules(root_dir: Path) -> list:
    """读取并解析根目录下的 .gitignore 文件规则"""
    rules = list(FORCE_IGNORE_PATTERNS)
    gitignore_path = root_dir / ".gitignore"

    if gitignore_path.exists():
        try:
            with open(gitignore_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith("#") and not line.startswith("!"):
                        rules.append(line)
        except Exception as e:
            print(f"[警告] 读取 .gitignore 失败: {e}，将使用内置默认忽略规则。")

    return sorted(list(set(rules)))


def should_ignore(rel_path_str: str, rules: list) -> bool:
    """判断文件/目录是否符合忽略规则（传统 ZIP 模式）"""
    rel_path_str = rel_path_str.replace("\\", "/")
    parts = rel_path_str.split("/")

    ignored_dirs = {
        ".git",
        ".venv",
        "venv",
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
        ".claude",
        ".gemini",
        "logs",
        "output",
        "scratch",
        ".runtime-packages",
        ".superpowers",
        ".idea",
        ".codegraph",
        "exhibition_boards",
        "extracted_images",
        "extracted_pptx_images",
        "project_video",
        "附件",
        "node_modules",
        "release",
        "WinPython",
        "frontend-dist",
        "bundled",
    }
    for p in parts:
        if p in ignored_dirs:
            return True

    ignored_exts = {".zip", ".rar", ".tar.gz", ".docx", ".pptx", ".pdf"}
    file_name = parts[-1]
    for ext in ignored_exts:
        if file_name.endswith(ext):
            return True

    ignored_names = {".env", ".env.local"}
    if file_name in ignored_names:
        return True

    for rule in rules:
        clean_rule = rule.strip("/")
        if (
            clean_rule in ignored_dirs
            or any(clean_rule.endswith(ext) for ext in ignored_exts)
            or clean_rule in ignored_names
        ):
            continue

        if (
            fnmatch.fnmatch(rel_path_str, clean_rule)
            or fnmatch.fnmatch(rel_path_str, f"*/{clean_rule}")
            or fnmatch.fnmatch(rel_path_str, f"{clean_rule}/*")
            or any(fnmatch.fnmatch(p, clean_rule) for p in parts)
        ):
            return True

    return False


def package_project(root_path: Path, output_zip: Path):
    """打包项目骨架 ZIP（供 CI Release 使用）"""
    rules = load_gitignore_rules(root_path)
    print(f"[*] 已载入 {len(rules)} 条忽略匹配规则。")
    print(f"[*] 开始扫描项目目录: {root_path}")

    added_count = 0
    ignored_count = 0
    placeholder_count = 0

    with zipfile.ZipFile(output_zip, "w", zipfile.ZIP_DEFLATED) as zip_file:
        for root, dirs, files in os.walk(root_path):
            rel_root = Path(root).relative_to(root_path)

            pruned_dirs = []
            for d in dirs:
                rel_dir_path = rel_root / d
                if should_ignore(str(rel_dir_path), rules):
                    ignored_count += 1
                else:
                    pruned_dirs.append(d)
            dirs[:] = pruned_dirs

            for file in files:
                file_path = Path(root) / file
                rel_path = file_path.relative_to(root_path)
                rel_path_str = str(rel_path)

                if output_zip.name == rel_path.name:
                    continue

                if should_ignore(rel_path_str, rules):
                    ignored_count += 1
                    continue

                try:
                    file_size = file_path.stat().st_size
                    if file_size > FILE_SIZE_LIMIT_BYTES:
                        placeholder_name = f"{rel_path_str}.placeholder.txt"
                        placeholder_content = (
                            f"Placeholder File\n"
                            f"================\n"
                            f"源文件: {rel_path_str}\n"
                            f"实际体积: {file_size / (1024 * 1024):.2f} MB\n"
                            f"状态说明: 因体积超过系统限制（10MB）或为本地 GIS 矢量大资产，已自动过滤打包。\n"
                            f"获取方法: 请从小组成员或指定数据源获取原始文件并放至对应目录下。\n"
                        )
                        zip_file.writestr(placeholder_name, placeholder_content)
                        placeholder_count += 1
                        continue
                except Exception as e:
                    print(f"[警告] 无法读取文件状态 {rel_path_str}: {e}")

                try:
                    zip_file.write(file_path, arcname=rel_path_str)
                    added_count += 1
                except Exception as e:
                    print(f"[错误] 写入 ZIP 失败 {rel_path_str}: {e}")

    print("\n" + "=" * 50)
    print("打包任务圆满完成！")
    print(f"输出路径: {output_zip.absolute()}")
    print(f"成功归档文件: {added_count} 个")
    print(f"已生成大文件占位符: {placeholder_count} 个")
    print(f"依据规则排除文件: {ignored_count} 处")
    print("=" * 50)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="UltimateDESIGN skeleton & student repo packager")
    parser.add_argument("--student", action="store_true", help="Export clean student handover repo via strict whitelist")
    parser.add_argument("--out-dir", type=Path, default=None, help="Target directory for --student mode")
    parser.add_argument("--max-total-mb", type=float, default=200.0, help="Total repo size limit in MB")
    parser.add_argument("--max-file-mb", type=float, default=50.0, help="Single file size limit in MB")
    args = parser.parse_args(argv)

    project_root = Path(__file__).resolve().parent.parent

    if args.student:
        if not args.out_dir:
            parser.error("--out-dir is required when --student is set")
        report = export_student_repo(
            project_root,
            args.out_dir,
            max_total_mb=args.max_total_mb,
            max_file_mb=args.max_file_mb,
            run_secret_gate=True,
        )
        print("=" * 60)
        print("[OK] Clean student repository exported & verified!")
        print(f"  Output dir  : {report['out_dir']}")
        print(f"  File count  : {report['file_count']}")
        print(f"  Total size  : {report['total_mb']:.2f} MB (limit {args.max_total_mb:.0f} MB)")
        print(f"  Largest file: {report['largest_file']} ({report['largest_mb']:.2f} MB)")
        print("  Security    : PASSED (--strict-handover)")
        print("=" * 60)
        return 0

    output_archive = project_root / "ultimate_design_skeleton.zip"
    if output_archive.exists():
        output_archive.unlink()
    package_project(project_root, output_archive)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
