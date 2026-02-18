"""Tests for cloud_scythe.utils module."""

from cloud_scythe.utils import DirGroup, FileEntry, UIUtils


class TestFormatSize:
    def test_bytes(self) -> None:
        assert UIUtils.format_size(500) == "500.00B"

    def test_kilobytes(self) -> None:
        assert UIUtils.format_size(1024) == "1.00KB"

    def test_megabytes(self) -> None:
        assert UIUtils.format_size(1024**2) == "1.00MB"

    def test_gigabytes(self) -> None:
        assert UIUtils.format_size(1024**3) == "1.00GB"

    def test_terabytes(self) -> None:
        assert UIUtils.format_size(1024**4) == "1.00TB"

    def test_zero(self) -> None:
        assert UIUtils.format_size(0) == "0.00B"


class TestParseSizeToBytes:
    def test_kilobytes(self) -> None:
        assert UIUtils.parse_size_to_bytes("1.00KB") == 1024

    def test_megabytes(self) -> None:
        assert UIUtils.parse_size_to_bytes("1.00MB") == 1024**2

    def test_empty(self) -> None:
        assert UIUtils.parse_size_to_bytes("") == 0

    def test_error_string(self) -> None:
        assert UIUtils.parse_size_to_bytes("Error") == 0

    def test_ellipsis(self) -> None:
        assert UIUtils.parse_size_to_bytes("...") == 0

    def test_gigabytes(self) -> None:
        assert UIUtils.parse_size_to_bytes("2.50GB") == int(2.50 * 1024**3)


class TestTruncate:
    def test_short_string(self) -> None:
        result = UIUtils.truncate("hello", 10)
        assert len(result) == 10
        assert result.startswith("hello")

    def test_long_string(self) -> None:
        result = UIUtils.truncate("a" * 50, 20)
        assert len(result) == 20
        assert "..." in result

    def test_very_short_max(self) -> None:
        assert UIUtils.truncate("hello", 3) == "..."

    def test_exact_length(self) -> None:
        result = UIUtils.truncate("hello", 5)
        assert result == "hello"


class TestNormalizePath:
    def test_absolute_path(self) -> None:
        assert UIUtils.normalize_path("/foo/bar") == "/foo/bar"

    def test_relative_path(self) -> None:
        assert UIUtils.normalize_path("bar", "/foo") == "/foo/bar"

    def test_root(self) -> None:
        assert UIUtils.normalize_path("/") == "/"

    def test_double_slashes(self) -> None:
        assert UIUtils.normalize_path("//foo//bar//") == "/foo/bar"

    def test_relative_with_root_parent(self) -> None:
        assert UIUtils.normalize_path("file.txt", "/") == "/file.txt"

    def test_nested_relative(self) -> None:
        assert UIUtils.normalize_path("sub/file.txt", "/top") == "/top/sub/file.txt"


class TestFileEntry:
    def test_from_json(self) -> None:
        data = {
            "Path": "test.txt",
            "Size": 1024,
            "ModTime": "2025-01-01T00:00:00Z",
            "MimeType": "text/plain",
            "Hashes": {"sha1": "abc123", "md5": "def456"},
        }
        entry = FileEntry.from_json(data)
        assert entry.size == 1024
        assert entry.sha1 == "abc123"
        assert entry.md5 == "def456"
        assert entry.best_hash == "abc123"

    def test_from_json_no_hash(self) -> None:
        data = {"Path": "test.txt", "Size": 0, "Hashes": {}}
        entry = FileEntry.from_json(data)
        assert entry.best_hash is None

    def test_to_json_roundtrip(self) -> None:
        data = {
            "Path": "test.txt",
            "Size": 1024,
            "ModTime": "2025-01-01T00:00:00Z",
            "MimeType": "text/plain",
            "Hashes": {"sha1": "abc123"},
        }
        entry = FileEntry.from_json(data, "/root")
        result = entry.to_json()
        assert result["Size"] == 1024
        assert result["Hashes"]["sha1"] == "abc123"
        assert result["Path"] == "/root/test.txt"

    def test_from_json_with_absolute_path(self) -> None:
        data = {"Path": "/absolute/path.txt", "Size": 512, "Hashes": {}}
        entry = FileEntry.from_json(data, "/ignored")
        assert entry.path == "/absolute/path.txt"

    def test_best_hash_prefers_sha1(self) -> None:
        data = {
            "Path": "f.txt",
            "Size": 0,
            "Hashes": {"md5": "mmm", "sha1": "sss"},
        }
        entry = FileEntry.from_json(data)
        assert entry.best_hash == "sss"

    def test_best_hash_falls_back_to_md5(self) -> None:
        data = {"Path": "f.txt", "Size": 0, "Hashes": {"md5": "mmm"}}
        entry = FileEntry.from_json(data)
        assert entry.best_hash == "mmm"


class TestDirGroup:
    def test_creation(self) -> None:
        dg = DirGroup(path="/photos", size=1024**3, count=100)
        assert dg.path == "/photos"
        assert dg.size == 1024**3
        assert dg.count == 100
