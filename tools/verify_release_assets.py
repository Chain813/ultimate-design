"""Check all downloaded GitHub release assets before an OSS-only sync."""
from __future__ import annotations

from hashlib import file_digest
from pathlib import Path
import sys


def verify_assets(directory: Path, manifest: str) -> None:
    pending = {path.name for path in directory.iterdir()}
    if not pending:
        raise ValueError("No release assets")
    for line in manifest.splitlines():
        digest, name = line.split("\t", 1)
        if name not in pending:
            raise ValueError(f"Missing or duplicate asset: {name}")
        path = directory / name
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"Invalid release asset: {name}")
        with path.open("rb") as stream:
            if digest != "sha256:" + file_digest(stream, "sha256").hexdigest():
                raise ValueError(f"Missing or incorrect release digest: {name}")
        pending.remove(name)
    if pending:
        raise ValueError(f"Unexpected assets: {sorted(pending)}")


if __name__ == "__main__":
    verify_assets(Path(sys.argv[1]), Path(sys.argv[2]).read_text(encoding="utf-8"))
