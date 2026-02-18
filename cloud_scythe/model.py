"""Data model for duplicate detection and directory triage."""

import hashlib
import json
import os
from collections import defaultdict
from typing import Any

from cloud_scythe.config import SortMode, logger
from cloud_scythe.utils import DirGroup, FileEntry, UIUtils


class AppModel:
    """Model for managing file groups and triage state."""

    def __init__(self, map_file: str):
        self.map_file = map_file
        self.groups: list[list[FileEntry]] = []
        self.selected_paths: set[str] = set()
        self.dir_groups: list[list[DirGroup]] = []
        self.flat_rows: list[dict[str, Any]] = []
        self.sort_mode = SortMode.SIZE_DESC
        self.total_files = 0
        self.total_duplicate_size = 0
        self.total_groups = 0

    def load_data(self, triage_mode: bool = False) -> tuple[bool, str]:
        """Load and process map data.

        Returns (success, error_code) tuple.
        """
        if not os.path.exists(self.map_file):
            return False, "MISSING_MAP"
        try:
            with open(self.map_file) as f:
                data = json.load(f)
            self.total_files = len(data)
            if triage_mode:
                return self._process_dir_triage(data)
            return self._process_file_duplicates(data)
        except json.JSONDecodeError as e:
            logger.error("Corrupt JSON in %s: %s", self.map_file, e)
            return False, "CORRUPT_JSON"
        except OSError as e:
            logger.error("Cannot read %s: %s", self.map_file, e)
            return False, "READ_ERROR"

    def _process_file_duplicates(self, data: list[dict]) -> tuple[bool, str]:
        """Group files by hash+size to find duplicates."""
        raw: dict[tuple[str, int], list[FileEntry]] = {}
        for item in data:
            entry = FileEntry.from_json(item)
            h = entry.best_hash
            if h:
                key = (h, entry.size)
                raw.setdefault(key, []).append(entry)

        self.groups = [sorted(g, key=lambda x: len(x.path)) for g in raw.values() if len(g) > 1]
        self.groups.sort(
            key=lambda x: x[0].size,
            reverse=(self.sort_mode == SortMode.SIZE_DESC),
        )
        self.total_groups = len(self.groups)
        self.total_duplicate_size = sum(sum(e.size for e in g[1:]) for g in self.groups)
        self.reflow_files()
        return True, ""

    def _process_dir_triage(self, data: list[dict]) -> tuple[bool, str]:
        """Group directories with identical content signatures.

        Uses hashlib.sha256 for stable, deterministic directory signatures
        instead of Python's built-in hash() which varies across sessions.
        """
        dir_contents: dict[str, list[FileEntry]] = defaultdict(list)
        for item in data:
            entry = FileEntry.from_json(item)
            dir_contents[os.path.dirname(entry.path)].append(entry)

        sig_groups: dict[str, list[DirGroup]] = defaultdict(list)
        for d, files in dir_contents.items():
            sig_data = sorted([(os.path.basename(f.path), f.size, f.sha1 or "") for f in files])
            sig = hashlib.sha256(json.dumps(sig_data, sort_keys=True).encode()).hexdigest()
            size = sum(f.size for f in files)
            sig_groups[sig].append(DirGroup(path=d, size=size, count=len(files)))

        self.dir_groups = [
            sorted(g, key=lambda x: len(x.path)) for g in sig_groups.values() if len(g) > 1
        ]
        self.dir_groups.sort(
            key=lambda x: x[0].size,
            reverse=(self.sort_mode == SortMode.SIZE_DESC),
        )
        self.total_groups = len(self.dir_groups)
        self.total_duplicate_size = sum(sum(d.size for d in g[1:]) for g in self.dir_groups)
        self.reflow_dirs()
        return True, ""

    def reflow_files(self) -> None:
        """Rebuild flat row list for file duplicate view."""
        self.flat_rows = []
        for g in self.groups:
            self.flat_rows.append(
                {
                    "t": "h",
                    "v": f"Group: {UIUtils.format_size(g[0].size)} | {len(g)} copies",
                }
            )
            for f in g:
                self.flat_rows.append({"t": "f", "v": f})
        self.flat_rows.append({"t": "b", "v": "EXECUTE DELETION"})

    def reflow_dirs(self) -> None:
        """Rebuild flat row list for directory triage view."""
        self.flat_rows = []
        for g in self.dir_groups:
            self.flat_rows.append(
                {
                    "t": "h",
                    "v": (f"Dir Group: {UIUtils.format_size(g[0].size)} ({g[0].count} files)"),
                }
            )
            for d in g:
                self.flat_rows.append({"t": "d", "v": d})
        self.flat_rows.append({"t": "b", "v": "EXECUTE DIRECTORY DELETION"})

    def get_stats(self) -> dict[str, Any]:
        """Get summary statistics for the space savings dashboard."""
        return {
            "total_files": self.total_files,
            "total_groups": self.total_groups,
            "total_duplicate_size": self.total_duplicate_size,
            "total_duplicate_size_fmt": UIUtils.format_size(self.total_duplicate_size),
            "selected_count": len(self.selected_paths),
        }

    def generate_report(self) -> dict[str, Any]:
        """Generate a full report suitable for headless mode JSON output."""
        report: dict[str, Any] = {
            "map_file": self.map_file,
            "stats": self.get_stats(),
            "groups": [],
        }
        for g in self.groups:
            report["groups"].append(
                {
                    "size": g[0].size,
                    "size_fmt": UIUtils.format_size(g[0].size),
                    "copies": len(g),
                    "paths": [e.path for e in g],
                }
            )
        return report
