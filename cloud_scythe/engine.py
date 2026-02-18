"""Cloud storage engine for scanning and managing files via rclone."""

from __future__ import annotations

import csv
import datetime
import json
import os
import re
import subprocess
import threading
import time
from collections.abc import Callable
from typing import Any

from cloud_scythe.config import (
    AUDIT_LOG,
    BASE_MAP_NAME,
    LATEST_MAP_SUFFIX,
    MIN_RCLONE_VERSION,
    PROTECTED_REGEX,
    SCAN_CHECKPOINT,
    SCAN_TEMP_DATA,
    SECURE_FILE_MODE,
    logger,
)
from cloud_scythe.utils import FileEntry, UIUtils

ProgressCallback = Callable[[str, int, str], None]


class RcloneError(Exception):
    """Raised when rclone operations fail."""


class ProtectedPathError(Exception):
    """Raised when attempting to modify a protected path."""


class pCloudEngine:  # noqa: N801
    """Engine for interacting with cloud storage via rclone."""

    def __init__(self, remote: str, dry_run: bool = False):
        self.remote = remote.strip().rstrip(":") + ":" if remote else ""
        self.dry_run = dry_run
        self._abort_event = threading.Event()
        self.current_folder = ""
        self.files_found = 0
        self.last_generated_map = ""

    @staticmethod
    def check_rclone_version() -> tuple[bool, str]:
        """Verify rclone is installed and meets minimum version requirement."""
        try:
            res = subprocess.run(
                ["rclone", "version"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if res.returncode != 0:
                return False, "rclone not found or returned an error"
            first_line = res.stdout.splitlines()[0] if res.stdout else ""
            match = re.search(r"v(\d+)\.(\d+)\.(\d+)", first_line)
            if not match:
                return False, f"Could not parse rclone version: {first_line}"
            version = tuple(int(x) for x in match.groups())
            if version < MIN_RCLONE_VERSION:
                return False, (
                    f"rclone {'.'.join(map(str, version))} found, "
                    f"minimum required: {'.'.join(map(str, MIN_RCLONE_VERSION))}"
                )
            return True, f"rclone {'.'.join(map(str, version))}"
        except FileNotFoundError:
            return False, "rclone is not installed"
        except subprocess.TimeoutExpired:
            return False, "rclone version check timed out"

    def get_remotes(self) -> list[str]:
        """list configured rclone remotes."""
        try:
            res = subprocess.run(
                ["rclone", "listremotes"],
                capture_output=True,
                text=True,
                check=True,
                timeout=15,
            )
            return [line.strip() for line in res.stdout.splitlines() if line.strip()]
        except subprocess.CalledProcessError as e:
            logger.error("Failed to list remotes: %s", e.stderr)
            return []
        except (FileNotFoundError, subprocess.TimeoutExpired) as e:
            logger.error("rclone error: %s", e)
            return []

    def get_dirs(self) -> list[str]:
        """list top-level directories on the remote."""
        try:
            res = subprocess.run(
                ["rclone", "lsf", "--dirs-only", "--", self.remote],
                capture_output=True,
                text=True,
                timeout=15,
            )
            dirs = ["/"] + [UIUtils.normalize_path(d) for d in res.stdout.splitlines() if d.strip()]
            return dirs
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as e:
            logger.error("Failed to list dirs: %s", e)
            return ["/"]
        except FileNotFoundError:
            logger.error("rclone not found")
            return ["/"]

    def get_dir_stats(self, dir_path: str) -> str:
        """Get the total size of a directory."""
        target = self.remote + (dir_path.lstrip("/") if dir_path != "/" else "")
        for attempt in range(5):
            try:
                res = subprocess.run(
                    ["rclone", "size", "--json", "--", target],
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                if res.returncode == 0:
                    data = json.loads(res.stdout)
                    return UIUtils.format_size(data["bytes"])
            except (subprocess.TimeoutExpired, json.JSONDecodeError, KeyError) as e:
                logger.warning(
                    "get_dir_stats attempt %d for %s failed: %s",
                    attempt + 1,
                    dir_path,
                    e,
                )
                time.sleep(0.5 * (attempt + 1))
            except FileNotFoundError:
                logger.error("rclone not found")
                return "Error"
        return "Error"

    @staticmethod
    def validate_path(path: str) -> bool:
        """Check that a path is not protected."""
        if PROTECTED_REGEX.match(path):
            logger.warning("Path is protected: %s", path)
            return False
        return True

    def abort(self) -> None:
        """Signal the engine to abort current operation."""
        self._abort_event.set()

    def scan_batch(
        self,
        sub_paths: list[str],
        progress_cb: ProgressCallback,
    ) -> str | None:
        """Scan directories and build a file map.

        Returns None on success, or an error/status string.
        """
        self._abort_event.clear()

        # Load checkpoint of already-finished folders
        finished: set[str] = set()
        if os.path.exists(SCAN_CHECKPOINT):
            try:
                with open(SCAN_CHECKPOINT) as f:
                    finished = {line.strip() for line in f if line.strip()}
            except OSError as e:
                logger.warning("Could not read checkpoint: %s", e)

        # Build set of already-seen paths from temp data for dedup during scan
        seen_paths: dict[str, bool] = {}
        if os.path.exists(SCAN_TEMP_DATA):
            try:
                with open(SCAN_TEMP_DATA) as existing:
                    for line in existing:
                        try:
                            item = json.loads(line)
                            seen_paths[item["Path"]] = True
                        except (json.JSONDecodeError, KeyError):
                            continue
            except OSError:
                pass

        # Open temp data for appending
        try:
            data_out = open(SCAN_TEMP_DATA, "a")  # noqa: SIM115
        except OSError as e:
            logger.error("Cannot open temp data file: %s", e)
            return "File Error"

        try:
            for folder in sub_paths:
                if self._abort_event.is_set():
                    break

                self.current_folder = UIUtils.normalize_path(folder)
                if self.current_folder in finished:
                    continue

                target = self.remote + (
                    self.current_folder.lstrip("/") if self.current_folder != "/" else ""
                )
                cmd = [
                    "rclone",
                    "lsjson",
                    "-R",
                    "--hash",
                    "--files-only",
                    "--",
                    target,
                ]

                try:
                    proc = subprocess.Popen(
                        cmd,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                    )

                    # Read line-by-line for responsive abort + progress,
                    # then parse the complete JSON array for correctness
                    assert proc.stdout is not None  # noqa: S101  # guaranteed by PIPE
                    stdout_lines: list[str] = []
                    while True:
                        if self._abort_event.is_set():
                            proc.terminate()
                            try:
                                proc.wait(timeout=5)
                            except subprocess.TimeoutExpired:
                                proc.kill()
                            break
                        line = proc.stdout.readline()
                        if not line:
                            if proc.poll() is not None:
                                break
                            continue
                        stdout_lines.append(line)
                        if '"Path"' in line:
                            self.files_found += 1
                            progress_cb(
                                self.current_folder,
                                self.files_found,
                                "Scanning...",
                            )

                    if self._abort_event.is_set():
                        break

                    stdout = "".join(stdout_lines)
                    stderr = proc.stderr.read() if proc.stderr else ""

                    if proc.returncode != 0:
                        logger.error(
                            "rclone lsjson failed for %s: %s",
                            self.current_folder,
                            stderr,
                        )
                        continue

                    # Parse the complete JSON array
                    try:
                        items = json.loads(stdout) if stdout.strip() else []
                    except json.JSONDecodeError as e:
                        logger.error(
                            "JSON parse error for %s: %s",
                            self.current_folder,
                            e,
                        )
                        continue

                    for raw_item in items:
                        entry = FileEntry.from_json(raw_item, self.current_folder)
                        if entry.path not in seen_paths:
                            seen_paths[entry.path] = True
                            data_out.write(json.dumps(entry.to_json()) + "\n")

                    # Mark folder as completed in checkpoint
                    try:
                        with open(SCAN_CHECKPOINT, "a") as cp:
                            cp.write(self.current_folder + "\n")
                    except OSError as e:
                        logger.warning("Could not write checkpoint: %s", e)
                    finished.add(self.current_folder)

                except FileNotFoundError:
                    logger.error("rclone not found")
                    break
                except subprocess.SubprocessError as e:
                    logger.error("Subprocess error scanning %s: %s", folder, e)
                    continue
        finally:
            data_out.close()

        if not self._abort_event.is_set():
            self.last_generated_map = self._compile_final()
            return None
        return "Paused"

    def scan_incremental(
        self,
        sub_paths: list[str],
        previous_map: str,
        progress_cb: ProgressCallback,
    ) -> str | None:
        """Perform an incremental scan comparing against a previous map.

        Only re-scans folders where file counts or total sizes have changed,
        dramatically reducing API calls for subsequent runs.
        """
        if not previous_map or not os.path.exists(previous_map):
            logger.info("No previous map found, performing full scan")
            return self.scan_batch(sub_paths, progress_cb)

        try:
            with open(previous_map) as f:
                old_data = json.load(f)
        except (json.JSONDecodeError, OSError) as e:
            logger.warning("Could not read previous map: %s — doing full scan", e)
            return self.scan_batch(sub_paths, progress_cb)

        # Index old data by directory
        old_by_dir: dict[str, list] = {}
        for item in old_data:
            dir_path = os.path.dirname(item.get("Path", ""))
            old_by_dir.setdefault(dir_path, []).append(item)

        changed_dirs: list[str] = []
        unchanged_entries: list[dict] = []

        for folder in sub_paths:
            norm_folder = UIUtils.normalize_path(folder)
            target = self.remote + (norm_folder.lstrip("/") if norm_folder != "/" else "")
            try:
                res = subprocess.run(
                    ["rclone", "size", "--json", "--", target],
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                if res.returncode == 0:
                    new_info = json.loads(res.stdout)
                    old_items = old_by_dir.get(norm_folder, [])
                    old_size = sum(i.get("Size", 0) for i in old_items)
                    old_count = len(old_items)
                    if (
                        new_info.get("count", 0) == old_count
                        and new_info.get("bytes", 0) == old_size
                    ):
                        unchanged_entries.extend(old_items)
                        progress_cb(norm_folder, self.files_found, "Unchanged")
                        continue
            except (subprocess.TimeoutExpired, json.JSONDecodeError, KeyError):
                pass
            changed_dirs.append(folder)

        if not changed_dirs:
            self.last_generated_map = self._save_map(old_data)
            return None

        result = self.scan_batch(changed_dirs, progress_cb)
        if result is None and os.path.exists(SCAN_TEMP_DATA):
            # Merge unchanged with newly scanned
            new_entries: list[dict] = []
            try:
                with open(SCAN_TEMP_DATA) as f:
                    for line in f:
                        try:
                            new_entries.append(json.loads(line))
                        except json.JSONDecodeError:
                            continue
            except OSError:
                pass

            all_entries = unchanged_entries + new_entries
            seen: set[str] = set()
            deduped: list[dict] = []
            for entry in all_entries:
                p = entry.get("Path", "")
                if p not in seen:
                    seen.add(p)
                    deduped.append(entry)

            self.last_generated_map = self._save_map(deduped)
            return None

        return result

    def _compile_final(self) -> str:
        """Compile temporary scan data into the final map file."""
        if not os.path.exists(SCAN_TEMP_DATA):
            return ""

        final: list[dict] = []
        seen: set[str] = set()
        try:
            with open(SCAN_TEMP_DATA) as f:
                for line in f:
                    try:
                        item = json.loads(line)
                        path = item.get("Path", "")
                        if path not in seen:
                            final.append(item)
                            seen.add(path)
                    except json.JSONDecodeError:
                        continue
        except OSError as e:
            logger.error("Failed to read temp data: %s", e)
            return ""

        map_path = self._save_map(final)

        # Cleanup temp files
        for temp_file in [SCAN_CHECKPOINT, SCAN_TEMP_DATA]:
            try:
                if os.path.exists(temp_file):
                    os.remove(temp_file)
            except OSError as e:
                logger.warning("Could not remove %s: %s", temp_file, e)

        return map_path

    def _save_map(self, data: list[dict]) -> str:
        """Save map data to a timestamped JSON file and update the latest symlink."""
        d_str = datetime.datetime.now().strftime("%d-%m-%y")
        map_path = f"{BASE_MAP_NAME}_{d_str}.json"
        counter = 1
        while os.path.exists(map_path):
            map_path = f"{BASE_MAP_NAME}_{d_str}_{counter}.json"
            counter += 1

        try:
            with open(map_path, "w") as f:
                json.dump(data, f)
            os.chmod(map_path, SECURE_FILE_MODE)
        except OSError as e:
            logger.error("Failed to save map: %s", e)
            return ""

        # Use symlink instead of file copy for the "latest" pointer
        latest_link = f"{BASE_MAP_NAME}{LATEST_MAP_SUFFIX}"
        try:
            if os.path.islink(latest_link) or os.path.exists(latest_link):
                os.remove(latest_link)
            os.symlink(map_path, latest_link)
        except OSError as e:
            logger.warning("Could not create latest symlink: %s", e)

        logger.info("Map saved: %s (%d entries)", map_path, len(data))
        return map_path

    def delete_paths(
        self,
        paths: list[str],
        purge: bool = False,
    ) -> tuple[list[str], list[str]]:
        """Delete paths from remote.

        Enforces PROTECTED_REGEX, respects dry_run, and writes audit log.
        Returns (succeeded, failed) path lists.
        """
        succeeded: list[str] = []
        failed: list[str] = []
        action = "purge" if purge else "delete"

        for path in paths:
            if not self.validate_path(path):
                logger.error("Refusing to delete protected path: %s", path)
                failed.append(path)
                continue

            if self.dry_run:
                logger.info("[DRY RUN] Would %s: %s", action, path)
                self._write_audit_log(action, path)
                succeeded.append(path)
                continue

            target = self.remote + path.lstrip("/")
            try:
                res = subprocess.run(
                    ["rclone", action, "--", target],
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
                if res.returncode == 0:
                    succeeded.append(path)
                    self._write_audit_log(action, path)
                    logger.info("Deleted: %s", path)
                else:
                    failed.append(path)
                    logger.error(
                        "Failed to %s %s: %s",
                        action,
                        path,
                        res.stderr,
                    )
            except (subprocess.SubprocessError, FileNotFoundError) as e:
                failed.append(path)
                logger.error("Error deleting %s: %s", path, e)

        return succeeded, failed

    def _write_audit_log(self, action: str, path: str) -> None:
        """Append a deletion record to the audit CSV log."""
        try:
            file_exists = os.path.exists(AUDIT_LOG)
            with open(AUDIT_LOG, "a", newline="") as f:
                writer = csv.writer(f)
                if not file_exists:
                    writer.writerow(["timestamp", "action", "remote", "path", "dry_run"])
                writer.writerow(
                    [
                        datetime.datetime.now().isoformat(),
                        action,
                        self.remote,
                        path,
                        self.dry_run,
                    ]
                )
            if file_exists:
                os.chmod(AUDIT_LOG, SECURE_FILE_MODE)
        except OSError as e:
            logger.warning("Could not write audit log: %s", e)

    def get_file_info(self, path: str) -> dict[str, Any] | None:
        """Get detailed metadata for a single file."""
        target = self.remote + path.lstrip("/")
        try:
            res = subprocess.run(
                ["rclone", "lsjson", "--hash", "--", target],
                capture_output=True,
                text=True,
                timeout=15,
            )
            if res.returncode == 0:
                items: list[dict[str, Any]] = json.loads(res.stdout)
                if items:
                    return items[0]
        except (subprocess.SubprocessError, json.JSONDecodeError) as e:
            logger.error("Failed to get info for %s: %s", path, e)
        return None

    def get_file_preview(self, path: str, max_bytes: int = 512) -> str:
        """Get a text preview of a file's contents (first N bytes)."""
        target = self.remote + path.lstrip("/")
        try:
            res = subprocess.run(
                ["rclone", "cat", f"--count={max_bytes}", "--", target],
                capture_output=True,
                text=True,
                timeout=15,
            )
            if res.returncode == 0:
                return res.stdout
        except (subprocess.SubprocessError, FileNotFoundError) as e:
            logger.error("Failed to preview %s: %s", path, e)
        return "(preview unavailable)"
