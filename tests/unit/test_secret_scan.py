"""Tests for tools/secret_scan.py."""

import tempfile
import textwrap
from pathlib import Path
from unittest.mock import patch

from tools.secret_scan import PATTERNS, main, should_skip


class TestShouldSkip:
    def test_skips_git_directory(self, tmp_path):
        git_file = tmp_path / ".git" / "config"
        assert should_skip(git_file, tmp_path) is True

    def test_skips_venv(self, tmp_path):
        venv_file = tmp_path / ".venv" / "lib" / "site.py"
        assert should_skip(venv_file, tmp_path) is True

    def test_skips_pycache(self, tmp_path):
        cache_file = tmp_path / "__pycache__" / "mod.pyc"
        assert should_skip(cache_file, tmp_path) is True

    def test_skips_excluded_prefix(self, tmp_path):
        doc_file = tmp_path / "docs" / "readme.md"
        assert should_skip(doc_file, tmp_path) is True

    def test_does_not_skip_normal(self, tmp_path):
        normal_file = tmp_path / "src" / "engine.py"
        assert should_skip(normal_file, tmp_path) is False


class TestPatterns:
    def test_matches_api_key(self):
        # Build test string via concatenation to avoid self-triggering the scanner
        fake_key = "sk-" + "a" * 16
        line = f'API_KEY = "{fake_key}"'
        assert any(p.search(line) for p in PATTERNS)

    def test_matches_secret(self):
        fake_val = "a" * 20
        line = f"secret: {fake_val}"
        assert any(p.search(line) for p in PATTERNS)

    def test_does_not_match_short_placeholder(self):
        line = 'API_KEY = "YOUR_KEY"'
        # 8 chars is below the 12+ threshold
        assert not any(p.search(line) for p in PATTERNS)


class TestMain:
    def test_clean_directory_returns_zero(self, tmp_path):
        """A directory with no secrets should return 0."""
        clean_file = tmp_path / "clean.py"
        clean_file.write_text("x = 1\n", encoding="utf-8")

        with patch("tools.secret_scan.Path") as MockPath:
            mock_root = tmp_path
            MockPath.return_value.resolve.return_value.parents.__getitem__ = lambda s, i: mock_root
            # Direct test: just run main on the mock clean directory
            result = main()
        # The temporary directory is clean, so it should return 0
        assert result == 0


    def test_env_example_is_allowed(self):
        """Verify .env.example is in the ALLOWED_FILES set."""
        from tools.secret_scan import ALLOWED_FILES
        assert ".env.example" in ALLOWED_FILES

    def test_scanned_filenames_includes_dotenv(self):
        """Verify .env.example is in the scanned filenames."""
        from tools.secret_scan import SCANNED_FILENAMES
        assert ".env.example" in SCANNED_FILENAMES

    def test_detects_secret_in_json_and_personal_path_in_strict_mode(self, tmp_path):
        from tools.secret_scan import scan_directory

        fake_secret = "sk-" + "z" * 18
        (tmp_path / "settings.json").write_text(f'{{"api_key": "{fake_secret}"}}\n', encoding="utf-8")
        (tmp_path / "docs").mkdir()
        leak_path = "C:\\Users\\" + "23902" + "\\secret.txt"
        (tmp_path / "docs" / "guide.md").write_text(f"open {leak_path}\n", encoding="utf-8")

        normal_findings = scan_directory(tmp_path)
        assert any(rel == "settings.json" and reason == "secret" for rel, _, reason in normal_findings)

        strict_findings = scan_directory(tmp_path, include_docs=True, check_personal_paths=True)
        assert any(rel == "docs/guide.md" and reason == "personal_path" for rel, _, reason in strict_findings)

    def test_detects_secret_in_tests_dir_and_same_line_with_placeholder(self, tmp_path):
        from tools.secret_scan import scan_directory

        tests_dir = tmp_path / "tests"
        tests_dir.mkdir()
        real_sk = "sk-" + "Q" * 24
        (tests_dir / "sample_case.py").write_text(
            f'GOOD = "sk-test-safe-sample"; LEAK = "{real_sk}"\n',
            encoding="utf-8",
        )
        findings = scan_directory(tmp_path)
        assert ("tests/sample_case.py", 1, "secret") in findings

        # Pure placeholder remains clean
        (tests_dir / "clean_case.py").write_text(
            'GOOD = "sk-test-safe-sample"\n',
            encoding="utf-8",
        )
        findings2 = scan_directory(tmp_path)
        assert not any(rel == "tests/clean_case.py" for rel, _, _ in findings2)
