"""Safe direct-to-folder exporter for user-selected Harness process figures (PNG / SVG).

Security & Safety Invariants:
- Target folder must be an explicit absolute local path (no NUL bytes, no `..`, no system roots).
- Never overwrites or deletes existing files in the target directory (auto-suffixes `_2`, `_3`, ...).
- Never touches `workspace.duckdb`.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import shutil
from typing import Any, Iterable

from desktop.backend.harness_figures.store import FigureGalleryStore

_ILLEGAL_WIN_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
_MULTI_UNDERSCORE = re.compile(r"_+")

_FORBIDDEN_ROOTS_WIN = {
    "windows",
    "program files",
    "program files (x86)",
    "programdata",
    "system volume information",
    "$recycle.bin",
}
_FORBIDDEN_ROOTS_POSIX = {"/etc", "/bin", "/sbin", "/usr", "/var", "/sys", "/proc", "/dev", "/system"}


class ExportPathError(ValueError):
    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        self.code = code
        self.status_code = status_code
        super().__init__(message)


def _sanitize_stem(title: str, fallback: str) -> str:
    cleaned = _ILLEGAL_WIN_CHARS.sub("_", str(title or "").strip())
    cleaned = cleaned.replace(" ", "_").strip("._ ")
    cleaned = _MULTI_UNDERSCORE.sub("_", cleaned)
    if not cleaned:
        cleaned = fallback
    return cleaned[:64]


def _next_non_colliding_path(target_dir: Path, stem: str, ext: str) -> Path:
    candidate = target_dir / f"{stem}.{ext}"
    if not candidate.exists():
        return candidate
    for idx in range(2, 10_000):
        cand = target_dir / f"{stem}_{idx}.{ext}"
        if not cand.exists():
            return cand
    raise ExportPathError("TOO_MANY_COLLISIONS", f"目标目录中同名文件过多：{stem}.{ext}", status_code=409)


def validate_export_directory(raw_target_dir: str, *, project_dir: Path | None = None) -> Path:
    raw = str(raw_target_dir or "").strip()
    if not raw:
        raise ExportPathError("TARGET_DIR_REQUIRED", "请先填写或选择一个本地导出文件夹路径。")
    if "\x00" in raw:
        raise ExportPathError("INVALID_TARGET_DIR", "导出路径包含非法字符。")

    p = Path(raw)
    if ".." in p.parts:
        raise ExportPathError("PATH_TRAVERSAL_FORBIDDEN", "导出路径不允许包含上级跳转（..）。")
    if not p.is_absolute():
        raise ExportPathError("ABSOLUTE_PATH_REQUIRED", "请填写完整的本地绝对文件夹路径（例如 D:\\汇报配图）。")

    resolved = p.resolve()
    if resolved.exists() and not resolved.is_dir():
        raise ExportPathError("TARGET_NOT_A_DIRECTORY", "目标路径已存在且不是文件夹，请重新选择目录。")

    # Prevent exporting directly to drive root (e.g. C:\) or OS system directories
    if resolved == resolved.parent:
        raise ExportPathError("DRIVE_ROOT_FORBIDDEN", "请勿直接导出到磁盘根目录，请新建或选择一个子文件夹。")

    parts_lower = [part.lower() for part in resolved.parts]
    if len(parts_lower) >= 2 and parts_lower[1] in _FORBIDDEN_ROOTS_WIN:
        raise ExportPathError("SYSTEM_DIR_FORBIDDEN", "禁止导出到系统核心目录，请选择用户或项目目录。")
    posix_str = resolved.as_posix().lower()
    if any(posix_str == root or posix_str.startswith(root + "/") for root in _FORBIDDEN_ROOTS_POSIX):
        raise ExportPathError("SYSTEM_DIR_FORBIDDEN", "禁止导出到系统核心目录，请选择用户或项目目录。")

    if project_dir is not None:
        ws_file = (Path(project_dir).resolve() / "workspace.duckdb").resolve()
        if resolved == ws_file:
            raise ExportPathError("WORKSPACE_READONLY_VIOLATION", "禁止覆盖工程只读现状库。")

    try:
        resolved.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ExportPathError("TARGET_DIR_NOT_WRITABLE", f"无法创建或写入目标文件夹：{exc}", status_code=422) from exc

    return resolved


def export_figures_to_folder(
    *,
    project_dir: Path | str,
    project_id: str,
    figure_ids: Iterable[str],
    target_dir: str,
    formats: Iterable[str] = ("png",),
    include_manifest: bool = True,
) -> dict[str, Any]:
    """Copy user-selected figures directly into a custom local directory without overwriting existing files."""
    req_ids: list[str] = []
    for fid in figure_ids or []:
        s = str(fid or "").strip()
        if s and s not in req_ids:
            req_ids.append(s)
    if not req_ids:
        raise ExportPathError("NO_FIGURES_SELECTED", "请至少勾选 1 张要导出的过程图片。")

    norm_fmts: list[str] = []
    for f in formats or ():
        fc = str(f or "").strip().lower()
        if fc in ("png", "svg") and fc not in norm_fmts:
            norm_fmts.append(fc)
    if not norm_fmts:
        raise ExportPathError("NO_FORMATS_SELECTED", "请至少选择一种导出格式（PNG 或 SVG）。")

    dest_dir = validate_export_directory(target_dir, project_dir=Path(project_dir))
    store = FigureGalleryStore(project_dir, project_id)

    # Resolve all selected figures first, then sort in chronological workflow order (`seq_no` ASC)
    resolved_recs: list[dict[str, Any]] = []
    missing_ids: list[str] = []
    for fid in req_ids:
        rec = store.get_figure_internal(fid)
        if rec is None:
            missing_ids.append(fid)
        else:
            resolved_recs.append(rec)

    if not resolved_recs:
        raise ExportPathError("SELECTED_FIGURES_NOT_FOUND", "所选图片不存在或已被移除，请刷新图库后重试。", status_code=404)

    resolved_recs.sort(key=lambda r: int(r.get("seq_no") or 0))

    exported_files: list[dict[str, Any]] = []
    skipped_svg = 0
    manifest_items: list[dict[str, Any]] = []

    for idx, rec in enumerate(resolved_recs, start=1):
        fid = rec["figure_id"]
        stem = f"{idx:02d}_{_sanitize_stem(rec['title'], fid)}"
        written_for_fig: dict[str, str] = {}
        for fmt in norm_fmts:
            if fmt == "svg" and not rec.get("has_svg"):
                skipped_svg += 1
                continue
            src_path, _ = store.resolve_figure_file(fid, fmt)
            dst_path = _next_non_colliding_path(dest_dir, stem, fmt)
            shutil.copyfile(src_path, dst_path)
            written_for_fig[fmt] = dst_path.name
            exported_files.append({
                "figure_id": fid,
                "seq_no": rec["seq_no"],
                "title": rec["title"],
                "format": fmt,
                "filename": dst_path.name,
                "path": str(dst_path),
                "bytes": dst_path.stat().st_size,
            })

        manifest_items.append({
            "order": idx,
            "figure_id": fid,
            "seq_no": rec["seq_no"],
            "source_tool": rec["source_tool"],
            "title": rec["title"],
            "subtitle": rec["subtitle"],
            "receipt_id": rec["receipt_id"],
            "crs": rec["crs"],
            "metrics": rec["metrics"],
            "files": written_for_fig,
            "created_at": rec["created_at"],
        })

    manifest_path: str | None = None
    if include_manifest and manifest_items:
        m_path = _next_non_colliding_path(dest_dir, "00_图件指标清单", "json")
        payload = {
            "project_id": project_id,
            "exported_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            "figure_count": len(manifest_items),
            "formats": norm_fmts,
            "items": manifest_items,
        }
        m_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        manifest_path = str(m_path)

    return {
        "status": "ok",
        "project_id": project_id,
        "target_dir": str(dest_dir),
        "exported_figure_count": len(manifest_items),
        "exported_file_count": len(exported_files),
        "skipped_svg_count": skipped_svg,
        "missing_figure_ids": missing_ids,
        "files": exported_files,
        "manifest_path": manifest_path,
    }
