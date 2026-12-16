import json
from pathlib import Path
import struct

import pytest

from tools.build_desktop_release import ELECTRON_DIR, verify_packaged_electron_shell


def _asar_index(path, filenames):
    body = json.dumps({"files": {n: {"size": 1, "offset": "0"} for n in filenames}}).encode()
    payload = (len(body) + 4 + 3) & ~3
    path.write_bytes(struct.pack("<IIII", 4, payload + 4, payload, len(body)) + body)


def test_shell_module_closure_requires_close_guard(tmp_path: Path):
    asar = tmp_path / "app.asar"
    modules = {"main.cjs", "preload.cjs", "hotUpdater.cjs", "urbanDrawAuth.cjs"}
    _asar_index(asar, modules)
    with pytest.raises(RuntimeError, match="closeGuard"):
        verify_packaged_electron_shell(asar, ELECTRON_DIR)
    _asar_index(asar, modules | {"closeGuard.cjs"})
    verify_packaged_electron_shell(asar, ELECTRON_DIR)


def test_actual_builder_manifest_lists_close_guard():
    manifest = json.loads((ELECTRON_DIR / "package.json").read_text(encoding="utf-8"))
    assert "closeGuard.cjs" in manifest["build"]["files"]
