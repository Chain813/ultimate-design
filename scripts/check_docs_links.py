#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Verify relative Markdown links and reject personal local paths across all active docs."""

from __future__ import annotations

import re
import sys
from pathlib import Path
from urllib.parse import unquote

REPO_ROOT = Path(__file__).resolve().parents[1]

ROOT_DOC_NAMES = (
    "README.md",
    "README_EN.md",
    "CHANGELOG.md",
    "CONTRIBUTING.md",
    "SECURITY.md",
    "SKILLS.md",
)

EXTRA_DOC_RELPATHS = (
    "tools/README.md",
    "scripts/README_数据获取.md",
    ".gemini/skills/urban_platform_exclusive_skills.md",
)

# Directories under docs/ intentionally excluded from public link verification
EXCLUDED_DOC_DIRS = {"academic", "superpowers", "planning_materials", "regulations", "essays"}

LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
INLINE_CODE_RE = re.compile(r"`[^`]*`")
FENCE_RE = re.compile(r"^\s*(```+|~~~+)")
FORBIDDEN_RE = re.compile(
    r"(?i)file:///[A-Za-z]:/|[A-Za-z]:[\\/]+Users[\\/]+23902|[A-Za-z]:[\\/]+AI-based-project"
)


def collect_doc_files(root: Path = REPO_ROOT) -> list[Path]:
    seen: set[Path] = set()
    files: list[Path] = []

    def add_if_exists(path: Path) -> None:
        resolved = path.resolve()
        if resolved.exists() and resolved.is_file() and resolved not in seen:
            seen.add(resolved)
            files.append(path)

    for name in ROOT_DOC_NAMES:
        add_if_exists(root / name)

    docs_dir = root / "docs"
    if docs_dir.exists():
        for md in sorted(docs_dir.rglob("*.md")):
            rel_parts = md.relative_to(docs_dir).parts
            if rel_parts and rel_parts[0] in EXCLUDED_DOC_DIRS:
                continue
            add_if_exists(md)

    github_dir = root / ".github"
    if github_dir.exists():
        for md in sorted(github_dir.rglob("*.md")):
            add_if_exists(md)

    for rel in EXTRA_DOC_RELPATHS:
        add_if_exists(root / rel)

    return files


def check_docs(root: Path = REPO_ROOT) -> list[str]:
    errors: list[str] = []
    for doc in collect_doc_files(root):
        rel_doc = doc.relative_to(root).as_posix()
        text = doc.read_text(encoding="utf-8")
        in_fence = False

        for lineno, line in enumerate(text.splitlines(), start=1):
            if FORBIDDEN_RE.search(line):
                errors.append(f"{rel_doc}:{lineno}: forbidden local absolute path")

            if FENCE_RE.match(line):
                in_fence = not in_fence
                continue
            if in_fence:
                continue

            # Ignore inline code spans so shell/query examples don't trigger link false positives
            scannable = INLINE_CODE_RE.sub("", line)
            for match in LINK_RE.finditer(scannable):
                raw_target = match.group(1).strip()
                if not raw_target or raw_target.startswith(("http://", "https://", "mailto:", "#")):
                    continue
                target_path_str = unquote(raw_target.split("#", 1)[0]).strip()
                if not target_path_str:
                    continue
                resolved = (doc.parent / target_path_str).resolve()
                if not resolved.exists():
                    errors.append(f"{rel_doc}:{lineno}: broken link -> {raw_target}")

    return errors


def main() -> int:
    errors = check_docs()
    if errors:
        print("[ERROR] Documentation check failed:")
        for err in errors:
            print(f" - {err}")
        return 1
    checked = len(collect_doc_files())
    print(f"[OK] All {checked} active documentation files passed link and path checks.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
