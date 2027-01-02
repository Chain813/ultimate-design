"""Secret & privacy-path scanner for repository and student handover packages."""

from __future__ import annotations

import argparse
import logging
import os
import re
import sys
from pathlib import Path

PATTERNS = [
    # Quoted secret literals in Python / JSON / TypeScript / YAML / TOML
    re.compile(r"(?i)(api[_-]?key|secret|token)[\"']?\s*[:=]\s*[\"'][A-Za-z0-9_\-]{12,}[\"']"),
    # Unquoted secret values in .env / YAML / text (end of line, not code expressions)
    re.compile(r"(?i)(api[_-]?key|secret|token)\s*[:=]\s*[A-Za-z0-9_\-]{12,}\s*(?:#.*)?$"),
    # Explicit provider key prefixes anywhere
    re.compile(r"\bsk-[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bAIzaSy[0-9A-Za-z_\-]{33}\b"),
    re.compile(r"\bud_live_[0-9a-fA-F]{24,}\b"),
    re.compile(r"(?i)Baidu_Map_AK[\"']?\s*[:=]\s*[\"']?(?!YOUR_)[A-Za-z0-9]{10,}"),
]

PERSONAL_PATH_PATTERNS = [
    re.compile(r"(?i)[A-Za-z]:[\\/]+Users[\\/]+23902"),
    re.compile(r"(?i)[A-Za-z]:[\\/]+AI-based-project"),
    re.compile(r"(?i)file:///[A-Za-z]:/AI-based-project"),
]

# Tutorial / documentation placeholder patterns that are safe to ignore
KNOWN_SAFE_PATTERNS = [
    re.compile(r"(?i)your_\w+_key"),
    re.compile(r"(?i)your_\w+_ak"),
    re.compile(r"(?i)YOUR_BAIDU_MAP_AK"),
    re.compile(r"(?i)YOUR_DEEPSEEK_API_KEY"),
    re.compile(r"(?i)YOUR_GEMINI_API_KEY"),
    re.compile(r'(?i)API_KEY\s*=\s*"your_'),
    re.compile(r"(?i)ghp_xxxx"),
    re.compile(r"(?i)AIzaSyx"),
    re.compile(r"(?i)PLACEHOLDER"),
    re.compile(r"(?i)sk-live-test-key"),
    re.compile(r"(?i)sk-test-"),
    re.compile(r"(?i)ud_live_(?:your_|example|placeholder|xxxx)"),
    re.compile(r"(?i)sessionToken"),
]

SCANNED_SUFFIXES = {
    ".py",
    ".md",
    ".txt",
    ".yaml",
    ".yml",
    ".toml",
    ".json",
    ".ts",
    ".tsx",
    ".cjs",
    ".ps1",
    ".bat",
}
SCANNED_FILENAMES = {".env.example"}
MAX_SCAN_BYTES = 2 * 1024 * 1024  # Skip >2 MB bulk JSON/lock files

EXCLUDED_PARTS = {
    ".agents",
    ".git",
    ".pytest_cache",
    ".ruff_cache",
    ".venv",
    ".runtime-packages",
    "venv",
    "node_modules",
    "__pycache__",
    "WinPython",
    "build",
    "dist",
    "release",
    "frontend-dist",
    "bundled",
}
EXCLUDED_PREFIXES = {
    "data/raw_images/",
    "data/streetview/",
    "docs/",
}
EXCLUDED_FILENAMES = {
    "package-lock.json",
    "pnpm-lock.yaml",
    "rag_knowledge.json",
    "AUDIT.md",
}
ALLOWED_FILES = {".env.example"}


def should_skip(path: Path, root: Path, *, include_docs: bool = False) -> bool:
    rel = path.relative_to(root).as_posix()
    if any(part in EXCLUDED_PARTS for part in path.parts):
        return True
    if path.name in EXCLUDED_FILENAMES:
        return True
    prefixes = (
        {p for p in EXCLUDED_PREFIXES if p != "docs/"}
        if include_docs
        else EXCLUDED_PREFIXES
    )
    return any(rel.startswith(prefix) for prefix in prefixes)


def _iter_candidate_files(root: Path):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in EXCLUDED_PARTS]
        base = Path(dirpath)
        for fname in filenames:
            yield base / fname


def scan_directory(
    root: Path,
    *,
    include_docs: bool = False,
    check_personal_paths: bool = False,
) -> list[tuple[str, int, str]]:
    """Scan a directory tree and return (rel_path, line_number, reason) findings."""
    findings: list[tuple[str, int, str]] = []
    for path in _iter_candidate_files(root):
        if not path.is_file() or should_skip(path, root, include_docs=include_docs):
            continue
        rel = path.relative_to(root).as_posix()
        if rel in ALLOWED_FILES:
            continue
        if path.suffix.lower() not in SCANNED_SUFFIXES and path.name not in SCANNED_FILENAMES:
            continue
        try:
            if path.stat().st_size > MAX_SCAN_BYTES:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            logging.debug("无法读取文件: %s", path, exc_info=True)
            continue

        is_scanner_self = rel in {"tools/secret_scan.py", "tests/unit/test_secret_scan.py", "tests/unit/test_demo_outputs_fallback.py"}
        for line_number, line in enumerate(text.splitlines(), start=1):
            safe_spans = [
                (m.start(), m.end())
                for safe in KNOWN_SAFE_PATTERNS
                for m in safe.finditer(line)
            ]
            has_unsafe_secret = False
            for pattern in PATTERNS:
                for match in pattern.finditer(line):
                    if not any(s0 < match.end() and s1 > match.start() for s0, s1 in safe_spans):
                        has_unsafe_secret = True
                        break
                if has_unsafe_secret:
                    break
            if has_unsafe_secret:
                findings.append((rel, line_number, "secret"))
                continue
            if check_personal_paths and not is_scanner_self:
                if any(p.search(line) for p in PERSONAL_PATH_PATTERNS):
                    findings.append((rel, line_number, "personal_path"))

    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Scan repository for secrets and personal paths")
    parser.add_argument("--target", type=Path, default=None, help="Directory to scan (defaults to repo root)")
    parser.add_argument(
        "--strict-handover",
        action="store_true",
        help="Also scan docs/ and reject hardcoded local user paths",
    )
    args = parser.parse_args(argv if argv is not None else [])

    root = args.target.resolve() if args.target else Path(__file__).resolve().parents[1]
    findings = scan_directory(
        root,
        include_docs=bool(args.strict_handover),
        check_personal_paths=bool(args.strict_handover),
    )

    if findings:
        print("[ERROR] Potential secrets or privacy leaks found:")
        for rel, line_number, reason in findings:
            print(f" - [{reason}] {rel}:{line_number}")
        return 1

    print("[OK] No obvious secrets found.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
