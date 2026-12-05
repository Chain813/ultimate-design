"""Verify offline DuckDB spatial extension resolution in bundled and source checkouts."""

from pathlib import Path

from src.core import spatial_engine_v2 as se

REPO_ROOT = Path(se.__file__).resolve().parents[2]
REPO_EXT = REPO_ROOT / "desktop" / "electron" / "bundled" / "runtime" / "duckdb_extensions"


def test_env_dir_has_highest_priority(monkeypatch, tmp_path):
    monkeypatch.setenv("UD_DUCKDB_EXT_DIR", str(tmp_path))
    cands = se.SpatialEngineV2._extension_dir_candidates()
    assert cands[0] == tmp_path


def test_repo_bundled_dir_is_a_candidate(monkeypatch):
    monkeypatch.delenv("UD_DUCKDB_EXT_DIR", raising=False)
    cands = se.SpatialEngineV2._extension_dir_candidates()
    assert REPO_EXT in cands


def test_load_spatial_extension_resets_extension_dir_before_online_fallback(monkeypatch, tmp_path):
    bad_dir = tmp_path / "empty_ext"
    bad_dir.mkdir()
    monkeypatch.setattr(se.SpatialEngineV2, "_extension_dir_candidates", staticmethod(lambda: [bad_dir]))

    executed: list[str] = []

    class FakeConn:
        def execute(self, sql: str):
            executed.append(sql)
            if sql == "LOAD spatial;" and "RESET extension_directory;" not in executed:
                raise RuntimeError("missing local extension")

    engine = se.SpatialEngineV2.__new__(se.SpatialEngineV2)
    engine._load_spatial_extension(FakeConn())

    assert any(s.startswith("SET extension_directory =") for s in executed)
    assert "RESET extension_directory;" in executed
    reset_idx = executed.index("RESET extension_directory;")
    assert executed[reset_idx + 1] == "LOAD spatial;"
