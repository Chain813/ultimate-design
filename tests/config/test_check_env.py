"""Tests for tools/check_env.py."""

import inspect

from tools.check_env import check_package, main, package_import_name


def test_package_import_name_known_mapping():
    assert package_import_name("beautifulsoup4") == "bs4"
    assert package_import_name("pillow") == "PIL"
    assert package_import_name("python-dotenv") == "dotenv"


def test_package_import_name_default():
    assert package_import_name("pandas") == "pandas"
    assert package_import_name("some-pkg") == "some_pkg"


def test_check_package_exists():
    assert check_package("sys") is True
    assert check_package("os") is True


def test_check_package_missing():
    assert check_package("nonexistent_package_xyz_999") is False


def test_critical_files_cover_desktop_runtime_without_legacy_streamlit():
    import tools.check_env as mod

    source = inspect.getsource(mod.main)
    assert "run_desktop.py" in source
    assert "desktop/backend/main.py" in source
    assert "desktop/backend/harness_core/agent_loop.py" in source
    assert "src/core/spatial_engine_v2.py" in source
    assert "data/rag_knowledge.json" in source
    assert "app.py" not in source
    assert "pages/" not in source
    assert "src/stages/" not in source


def test_main_returns_exit_code():
    result = main()
    assert isinstance(result, int)
    assert result in (0, 1)
