"""Utility functions and classes for Cloud Scythe Pro."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field


@dataclass
class FileEntry:
    """Represents a single file from the cloud storage scan."""

    path: str
    size: int
    mod_time: str = ""
    mime_type: str = ""
    hashes: dict[str, str] = field(default_factory=dict)
    is_dir: bool = False

    @property
    def sha1(self) -> str | None:
        """Return SHA1 hash if available."""
        return self.hashes.get("sha1")

    @property
    def md5(self) -> str | None:
        """Return MD5 hash if available."""
        return self.hashes.get("md5")

    @property
    def best_hash(self) -> str | None:
        """Return the best available hash (prefer SHA1)."""
        return self.sha1 or self.md5

    @classmethod
    def from_json(cls, data: dict, parent: str = "/") -> FileEntry:
        """Create a FileEntry from a raw JSON dict."""
        raw_path = data.get("Path", "")
        path = UIUtils.normalize_path(raw_path, parent)
        return cls(
            path=path,
            size=data.get("Size", 0),
            mod_time=data.get("ModTime", ""),
            mime_type=data.get("MimeType", ""),
            hashes=data.get("Hashes", {}),
            is_dir=data.get("IsDir", False),
        )

    def to_json(self) -> dict:
        """Serialize to a JSON-compatible dict."""
        return {
            "Path": self.path,
            "Size": self.size,
            "ModTime": self.mod_time,
            "MimeType": self.mime_type,
            "Hashes": self.hashes,
            "IsDir": self.is_dir,
        }


@dataclass
class DirGroup:
    """Represents a directory in the triage view."""

    path: str
    size: int
    count: int


class UIUtils:
    """Static utility methods for UI formatting."""

    @staticmethod
    def format_size(size: int) -> str:
        """Format byte count into human-readable string."""
        fsize = float(size)
        for unit in ["B", "KB", "MB", "GB", "TB"]:
            if fsize < 1024:
                return f"{fsize:.2f}{unit}"
            fsize /= 1024
        return f"{fsize:.2f}PB"

    @staticmethod
    def parse_size_to_bytes(size_str: str) -> int:
        """Parse a human-readable size string back to bytes."""
        if not size_str or size_str in ("...", "Error", "Unknown"):
            return 0
        units = {
            "B": 1,
            "KB": 1024,
            "MB": 1024**2,
            "GB": 1024**3,
            "TB": 1024**4,
            "PB": 1024**5,
        }
        match = re.match(r"(\d+\.?\d*)([A-Z]+)", size_str.strip())
        if match:
            num, unit = match.groups()
            return int(float(num) * units.get(unit, 1))
        return 0

    @staticmethod
    def truncate(text: str, max_len: int) -> str:
        """Truncate text with ellipsis in the middle if too long."""
        if len(text) <= max_len:
            return text.ljust(max_len)
        if max_len <= 5:
            return "..."
        half = max_len // 2
        return text[: half - 2] + "..." + text[-(half - 1) :]

    @staticmethod
    def normalize_path(path: str, parent: str = "/") -> str:
        """Normalize a file path, resolving relative paths against parent."""
        if path.startswith("/"):
            full = path
        else:
            p = parent.strip("/")
            f = path.strip("/")
            full = f"/{p}/{f}" if p else f"/{f}"
        normalized = re.sub(r"/+", "/", full).rstrip("/")
        return normalized if normalized else "/"


class Spinner:
    """Animated spinner character for TUI progress display."""

    CHARS = ("|", "/", "-", "\\")

    def get(self) -> str:
        """Return the current spinner character based on wall clock."""
        return self.CHARS[int(time.time() * 8) % 4]
