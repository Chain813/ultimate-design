#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Verify relative Markdown links and reject personal local paths in handover docs."""

from __future__ import annotations

import re
import sys
from pathlib import Path
from urllib.parse import unquote

REPO_ROOT = Path(__file__).resolve().parents[1]

TARGET_DOCS = [
    REPO_ROOT / "README.md",
    REPO_ROOT / "README_EN.md",
    REPO_ROOT / "CONTRIBUTING.md",
    REPO_ROOT / "CHANGELOG.md",
]

LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
FORBIDDEN_RE = re.compile(r"(?i)file:///[A-Za-z]:/|[A-Za-z]:[\\/]+Users[\\/]+23902")


def collect_doc_files(root: Path = REPO_ROOT) -> list[Path]:
    files = [p for p in TARGET_DOCS if p.exists()]
    handover_dir = root / "docs" / "handover"
    if handover_dir.exists():
        files.extend(sorted(handover_dir.glob("*.md")))
    return files


def check_docs(root: Path = REPO_ROOT) -> list[str]:
    errors: list[str] = []
    for doc in collect_doc_files(root):
        rel_doc = doc.relative_to(root).as_posix()
        text = doc.read_text(encoding="utf-8")

        for lineno, line in enumerate(text.splitlines(), start=1):
            if FORBIDDEN_RE.search(line):
                errors.append(f"{rel_doc}:{lineno}: forbidden local absolute path")

            for match in LINK_RE.finditer(line):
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
    print(f"[OK] All {checked} handover & root docs passed link and path checks.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
