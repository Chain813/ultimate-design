"""Safe ZIP extraction utility defending against Zip Slip, symlinks, and zip bombs."""

from __future__ import annotations

from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import stat
import zipfile

_CHUNK_BYTES = 64 * 1024
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)


def _is_windows_reserved_name(segment: str) -> bool:
    stem = segment.rstrip(" .").split(".", 1)[0].upper()
    return stem in _WINDOWS_RESERVED_NAMES


def _validate_zip_entry_name(raw_name: str) -> tuple[list[str], bool]:
    """Validate a raw ZIP member name and return normalized safe path parts and is_dir flag."""
    if not raw_name or "\x00" in raw_name:
        raise ValueError("ZIP 包含非法文件名（空文件名或 NUL 字节）。")

    if raw_name.startswith(("/", "\\")):
        raise ValueError(f"ZIP 包含绝对路径条目，已拒绝: {raw_name!r}")

    normalized = raw_name.replace("\\", "/")
    if _WINDOWS_DRIVE_RE.match(normalized) or PureWindowsPath(raw_name).drive or PurePosixPath(normalized).is_absolute():
        raise ValueError(f"ZIP 包含盘符或绝对路径条目，已拒绝: {raw_name!r}")

    is_dir = normalized.endswith("/")
    raw_parts = normalized.split("/")
    safe_parts: list[str] = []

    for idx, part in enumerate(raw_parts):
        if part == "":
            # Trailing slash on directory entry is allowed; internal empty segments are ignored.
            if idx == len(raw_parts) - 1 and is_dir:
                continue
            continue
        if part == "..":
            raise ValueError(f"ZIP 包含目录穿越路径，已拒绝: {raw_name!r}")
        if part == ".":
            continue
        if ":" in part:
            raise ValueError(f"ZIP 包含非法冒号路径段，已拒绝: {raw_name!r}")
        if _is_windows_reserved_name(part):
            raise ValueError(f"ZIP 包含 Windows 保留设备名，已拒绝: {raw_name!r}")
        safe_parts.append(part)

    if not safe_parts and not is_dir:
        raise ValueError(f"ZIP 包含无效文件路径，已拒绝: {raw_name!r}")

    return safe_parts, is_dir


def _validate_zip_entry_mode(info: zipfile.ZipInfo) -> None:
    unix_mode = info.external_attr >> 16
    if stat.S_ISLNK(unix_mode):
        raise ValueError(f"ZIP 包含符号链接条目，已拒绝: {info.filename!r}")
    file_type = stat.S_IFMT(unix_mode)
    if file_type not in (0, stat.S_IFREG, stat.S_IFDIR):
        raise ValueError(f"ZIP 包含不支持的特殊文件类型，已拒绝: {info.filename!r}")


def safe_extract_zip(
    archive_path: Path | str,
    target_dir: Path | str,
    *,
    max_files: int = 500,
    max_total_bytes: int = 256 * 1024 * 1024,
    max_single_file_bytes: int = 128 * 1024 * 1024,
) -> list[Path]:
    """Safely extract a ZIP archive into `target_dir` with Zip Slip, symlink, and zip-bomb guards."""
    archive = Path(archive_path)
    target_root = Path(target_dir).resolve()
    target_root.mkdir(parents=True, exist_ok=True)

    extracted: list[Path] = []
    with zipfile.ZipFile(archive, "r") as zf:
        infos = zf.infolist()
        if len(infos) > max_files:
            raise ValueError(f"ZIP 条目数量超过限制（最多 {max_files} 个）。")

        validated: list[tuple[zipfile.ZipInfo, Path, bool]] = []
        declared_total = 0

        for info in infos:
            _validate_zip_entry_mode(info)
            parts, name_is_dir = _validate_zip_entry_name(info.filename)
            is_dir = info.is_dir() or name_is_dir

            if info.file_size < 0 or info.file_size > max_single_file_bytes:
                raise ValueError(f"ZIP 单文件解压体积超过限制: {info.filename!r}")
            declared_total += info.file_size
            if declared_total > max_total_bytes:
                raise ValueError("ZIP 解压总体积超过安全限制。")

            if not parts:
                # Benign root directory marker like "./"
                continue

            dest = (target_root / Path(*parts)).resolve()
            if not dest.is_relative_to(target_root):
                raise ValueError(f"ZIP 解压路径越界，已拒绝: {info.filename!r}")
            if not is_dir and dest == target_root:
                raise ValueError(f"ZIP 文件目标路径非法，已拒绝: {info.filename!r}")

            validated.append((info, dest, is_dir))

        total_written = 0
        try:
            for info, dest, is_dir in validated:
                if is_dir:
                    dest.mkdir(parents=True, exist_ok=True)
                    if not dest.resolve().is_relative_to(target_root):
                        raise ValueError(f"ZIP 目录路径越界，已拒绝: {info.filename!r}")
                    continue

                dest.parent.mkdir(parents=True, exist_ok=True)
                if not dest.parent.resolve().is_relative_to(target_root):
                    raise ValueError(f"ZIP 父目录路径越界，已拒绝: {info.filename!r}")
                if dest.is_symlink():
                    raise ValueError(f"ZIP 目标文件为符号链接，已拒绝: {info.filename!r}")

                file_written = 0
                with zf.open(info, "r") as src, dest.open("wb") as dst:
                    while True:
                        remaining_file = max_single_file_bytes - file_written
                        remaining_total = max_total_bytes - total_written
                        read_size = min(_CHUNK_BYTES, max(1, remaining_file + 1), max(1, remaining_total + 1))
                        chunk = src.read(read_size)
                        if not chunk:
                            break
                        file_written += len(chunk)
                        total_written += len(chunk)
                        if file_written > max_single_file_bytes:
                            raise ValueError(f"ZIP 实际解压单文件体积超过限制: {info.filename!r}")
                        if total_written > max_total_bytes:
                            raise ValueError("ZIP 实际解压总体积超过安全限制。")
                        dst.write(chunk)

                extracted.append(dest)
        except Exception:
            for written_path in extracted:
                written_path.unlink(missing_ok=True)
            if "dest" in locals() and isinstance(dest, Path) and dest.is_file():
                dest.unlink(missing_ok=True)
            raise

    return extracted
