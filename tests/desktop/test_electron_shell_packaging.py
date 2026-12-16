import json
from pathlib import Path
import struct

import pytest

from tools.build_desktop_release import ELECTRON_DIR, verify_packaged_electron_shell


def _asar_index(path, filenames):
    files = {}
    chunks = []
    off = 0
    for name in filenames:
        content = (ELECTRON_DIR / name).read_bytes()
        files[name] = {"size": len(content), "offset": str(off)}
        chunks.append(content)
        off += len(content)
    body = json.dumps({"files": files}).encode()
    payload = (len(body) + 4 + 3) & ~3
    padding = bytes(payload - len(body) - 4)
    path.write_bytes(struct.pack("<IIII", 4, payload + 4, payload, len(body)) + body + padding + b"".join(chunks))


def test_shell_module_closure_requires_close_guard(tmp_path: Path):
    asar = tmp_path / "app.asar"
    modules = {"main.cjs", "preload.cjs", "hotUpdater.cjs", "urbanDrawAuth.cjs"}
    _asar_index(asar, modules)
    with pytest.raises(RuntimeError, match="closeGuard"):
        verify_packaged_electron_shell(asar, ELECTRON_DIR)
    _asar_index(asar, modules | {"closeGuard.cjs"})
    verify_packaged_electron_shell(asar, ELECTRON_DIR)
    raw = asar.read_bytes()
    asar.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
    with pytest.raises(RuntimeError, match="not the built source"):
        verify_packaged_electron_shell(asar, ELECTRON_DIR)


def test_actual_builder_manifest_lists_close_guard():
    manifest = json.loads((ELECTRON_DIR / "package.json").read_text(encoding="utf-8"))
    assert "closeGuard.cjs" in manifest["build"]["files"]
