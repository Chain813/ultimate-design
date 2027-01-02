"""No publication job may run without CI for the requested revision."""
from hashlib import sha256
from pathlib import Path

import pytest
import yaml

from tools.verify_release_assets import verify_assets


def test_all_release_modes_require_same_commit_ci():
    root = Path(__file__).resolve().parents[2] / ".github/workflows"
    ci = yaml.load((root / "ci.yml").read_text("utf8"), Loader=yaml.BaseLoader)
    release = yaml.load((root / "release.yml").read_text("utf8"), Loader=yaml.BaseLoader)
    jobs = release["jobs"]
    assert "workflow_call" in ci["on"]
    assert {"lint", "test", "frontend", "smoke"} <= set(ci["jobs"])
    assert jobs["ci"]["uses"] == "./.github/workflows/ci.yml"
    assert jobs["ci"]["permissions"] == {"contents": "read"}
    for name, job in jobs.items():
        if name != "ci":
            assert "ci" in job["needs"]
            if "always()" in job.get("if", ""):
                assert "needs.ci.result == 'success' &&" in job["if"]
    steps = jobs["sync-oss"]["steps"]
    script = "\n".join(s.get("run", "") for s in steps)
    assert script.index("FETCH_HEAD^{commit}") < script.index("verify_release_assets.py") < script.index("sync_release_to_oss.py")


def test_sync_requires_exact_manifest_and_verified_bytes(tmp_path):
    data = b"fixture"
    (tmp_path / "artifact.zip").write_bytes(data)
    manifest = f"sha256:{sha256(data).hexdigest()}\tartifact.zip\n"
    verify_assets(tmp_path, manifest)
    for invalid in ("", manifest * 2, manifest.replace("artifact", "absent"), "null\tartifact.zip"):
        with pytest.raises(ValueError):
            verify_assets(tmp_path, invalid)
    (tmp_path / "artifact.zip").write_bytes(b"changed")
    with pytest.raises(ValueError):
        verify_assets(tmp_path, manifest)
