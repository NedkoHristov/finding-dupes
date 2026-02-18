"""Configuration constants, enums, and logging setup for Cloud Scythe Pro."""

import logging
import re
from enum import Enum

# --- LOGGING ---
LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
LOG_FILE = "cloud_scythe.log"


def setup_logging(level: str = "WARNING", log_file: str = LOG_FILE) -> None:
    """Configure application-wide logging."""
    numeric_level = getattr(logging, level.upper(), logging.WARNING)
    logging.basicConfig(
        level=numeric_level,
        format=LOG_FORMAT,
        handlers=[
            logging.FileHandler(log_file, mode="a"),
            logging.StreamHandler(),
        ],
    )


logger = logging.getLogger("cloud_scythe")


# --- ENUMS ---
class SortMode(Enum):
    """Sort order for file/directory listings."""

    SIZE_DESC = "SIZE_DESC"
    SIZE_ASC = "SIZE_ASC"

    def toggle(self) -> "SortMode":
        """Return the opposite sort mode."""
        return SortMode.SIZE_ASC if self == SortMode.SIZE_DESC else SortMode.SIZE_DESC

    @property
    def label(self) -> str:
        """Human-readable label."""
        return "DESC" if self == SortMode.SIZE_DESC else "ASC"


class ViewMode(Enum):
    """Triage view mode."""

    FILE = "FILE"
    DIRECTORY = "DIR"


# --- CONSTANTS ---
BASE_MAP_NAME = "pcloud_map"
SCAN_CHECKPOINT = ".pcloud_scan_checkpoint"
SCAN_TEMP_DATA = ".pcloud_scan_data.tmp"
AUDIT_LOG = "pcloud_audit_log.csv"
LATEST_MAP_SUFFIX = "_latest.json"

PROTECTED_REGEX = re.compile(r"^/(Backup|DoNotDelete|System|.*\.config|.*\.ssh)", re.I)

MIN_RCLONE_VERSION = (1, 50, 0)

# File permissions: owner read/write only
SECURE_FILE_MODE = 0o600
