"""Tests for cloud_scythe.model module."""

import json

import pytest

from cloud_scythe.config import SortMode
from cloud_scythe.model import AppModel


@pytest.fixture()
def sample_map_data() -> list:
    """Sample map data with duplicates for testing."""
    return [
        {
            "Path": "/photos/img1.jpg",
            "Size": 1024000,
            "ModTime": "2025-01-01T00:00:00Z",
            "MimeType": "image/jpeg",
            "Hashes": {"sha1": "aaa111"},
        },
        {
            "Path": "/backup/img1_copy.jpg",
            "Size": 1024000,
            "ModTime": "2025-01-02T00:00:00Z",
            "MimeType": "image/jpeg",
            "Hashes": {"sha1": "aaa111"},
        },
        {
            "Path": "/docs/readme.txt",
            "Size": 512,
            "ModTime": "2025-03-01T00:00:00Z",
            "MimeType": "text/plain",
            "Hashes": {"sha1": "bbb222"},
        },
        {
            "Path": "/photos/img2.jpg",
            "Size": 2048000,
            "ModTime": "2025-02-01T00:00:00Z",
            "MimeType": "image/jpeg",
            "Hashes": {"sha1": "ccc333"},
        },
        {
            "Path": "/backup/img2_copy.jpg",
            "Size": 2048000,
            "ModTime": "2025-02-02T00:00:00Z",
            "MimeType": "image/jpeg",
            "Hashes": {"sha1": "ccc333"},
        },
    ]


@pytest.fixture()
def map_file(sample_map_data: list, tmp_path) -> str:
    """Create a temporary map file."""
    path = tmp_path / "test_map.json"
    with open(path, "w") as f:
        json.dump(sample_map_data, f)
    return str(path)


class TestAppModelFileDuplicates:
    def test_load_data_succeeds(self, map_file: str) -> None:
        model = AppModel(map_file)
        ok, err = model.load_data(False)
        assert ok is True
        assert err == ""

    def test_finds_duplicate_groups(self, map_file: str) -> None:
        model = AppModel(map_file)
        model.load_data(False)
        assert model.total_groups == 2

    def test_non_duplicates_excluded(self, map_file: str) -> None:
        model = AppModel(map_file)
        model.load_data(False)
        all_paths = [e.path for g in model.groups for e in g]
        assert "/docs/readme.txt" not in all_paths

    def test_stats(self, map_file: str) -> None:
        model = AppModel(map_file)
        model.load_data(False)
        stats = model.get_stats()
        assert stats["total_files"] == 5
        assert stats["total_groups"] == 2
        assert stats["selected_count"] == 0

    def test_duplicate_size_calculation(self, map_file: str) -> None:
        model = AppModel(map_file)
        model.load_data(False)
        # Each group has 2 copies, so duplicate size = one copy per group
        assert model.total_duplicate_size == 1024000 + 2048000

    def test_missing_map(self, tmp_path) -> None:
        model = AppModel(str(tmp_path / "nonexistent.json"))
        ok, err = model.load_data(False)
        assert ok is False
        assert err == "MISSING_MAP"

    def test_corrupt_json(self, tmp_path) -> None:
        path = tmp_path / "corrupt.json"
        path.write_text("not valid json{{{")
        model = AppModel(str(path))
        ok, err = model.load_data(False)
        assert ok is False
        assert err == "CORRUPT_JSON"

    def test_generate_report(self, map_file: str) -> None:
        model = AppModel(map_file)
        model.load_data(False)
        report = model.generate_report()
        assert "stats" in report
        assert "groups" in report
        assert len(report["groups"]) == 2

    def test_sort_toggle(self, map_file: str) -> None:
        model = AppModel(map_file)
        model.load_data(False)
        first_size = model.groups[0][0].size

        model.sort_mode = SortMode.SIZE_ASC
        model.load_data(False)
        assert model.groups[0][0].size <= first_size

    def test_flat_rows_have_execute_button(self, map_file: str) -> None:
        model = AppModel(map_file)
        model.load_data(False)
        buttons = [r for r in model.flat_rows if r["t"] == "b"]
        assert len(buttons) == 1
        assert "EXECUTE" in buttons[0]["v"]

    def test_flat_rows_contain_headers(self, map_file: str) -> None:
        model = AppModel(map_file)
        model.load_data(False)
        headers = [r for r in model.flat_rows if r["t"] == "h"]
        assert len(headers) == 2  # one per group


class TestAppModelDirTriage:
    def test_dir_triage_load(self, map_file: str) -> None:
        model = AppModel(map_file)
        ok, _err = model.load_data(True)
        assert ok is True

    def test_dir_triage_uses_hashlib(self, map_file: str) -> None:
        """Ensure dir triage works (hashlib gives deterministic results)."""
        model = AppModel(map_file)
        model.load_data(True)
        # Run again; groups should be identical
        model2 = AppModel(map_file)
        model2.load_data(True)
        assert len(model.dir_groups) == len(model2.dir_groups)

    def test_dir_triage_flat_rows_have_button(self, map_file: str) -> None:
        model = AppModel(map_file)
        model.load_data(True)
        buttons = [r for r in model.flat_rows if r["t"] == "b"]
        assert len(buttons) == 1
        assert "DIRECTORY" in buttons[0]["v"]
