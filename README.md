# Cloud Scythe Pro

A powerful TUI and CLI tool for finding and eliminating duplicate files in cloud storage via [rclone](https://rclone.org/).

## Features

- **Duplicate Detection** — Hash-based (SHA1/MD5) file deduplication across cloud storage
- **Directory Triage** — Identify entirely duplicated directory trees
- **Multi-Remote Support** — Scan across multiple rclone remotes (pCloud, Google Drive, S3, etc.)
- **Incremental Scans** — Only re-scan changed directories for faster subsequent runs
- **Interactive TUI** — Full terminal UI with keyboard navigation, sorting, and file previews
- **Headless / CLI Mode** — Non-interactive mode for automation and cron jobs with JSON output
- **Dry-Run Mode** — Preview all deletions without actually removing files
- **Space Savings Dashboard** — Visual overview of duplicate distribution and freed space
- **Audit Logging** — CSV audit trail of all deletion operations
- **Protected Paths** — Configurable regex to prevent accidental deletion of critical directories
- **Checkpoint / Resume** — Scan progress is checkpointed so interrupted scans can resume

## Prerequisites

- Python 3.10+
- [rclone](https://rclone.org/downloads/) v1.50.0+ configured with at least one remote

## Installation

### From source

```bash
git clone https://github.com/your-username/finding-dupes.git
cd finding-dupes
pip install -e .
```

### Development install

```bash
pip install -e ".[dev]"
pre-commit install
```

## Usage

### Interactive TUI

```bash
cloud-scythe
```

With options:

```bash
cloud-scythe --remote pcloud: --dry-run --log-level DEBUG
```

### Headless / CLI Mode

Generate a duplicate report:

```bash
cloud-scythe --headless --remote pcloud: --scan --output report.json
```

Auto-delete with a strategy:

```bash
cloud-scythe --headless --remote pcloud: --map-file pcloud_map_latest.json \
    --auto-delete longest-path --dry-run
```

Incremental scan:

```bash
cloud-scythe --headless --remote pcloud: --incremental --dirs /Photos /Documents
```

### CLI Options

| Flag | Description |
|------|-------------|
| `--remote NAME` | rclone remote name (e.g., `pcloud:`) |
| `--map-file PATH` | Load a previously generated map file |
| `--headless` | Non-interactive mode, outputs JSON |
| `--dry-run` | Preview changes without deleting |
| `--scan` | Run a full scan (headless) |
| `--incremental` | Run an incremental scan (headless) |
| `--dirs DIR [DIR ...]` | Directories to scan |
| `--auto-delete STRATEGY` | `oldest`, `newest`, `longest-path`, `shortest-path` |
| `--output PATH` | Write report to file instead of stdout |
| `--log-level LEVEL` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` |
| `--log-file PATH` | Log file path (default: `cloud_scythe.log`) |

## Keyboard Shortcuts

### Main Menu

| Key | Action |
|-----|--------|
| `↑` / `↓` | Navigate |
| `Enter` | Select |
| `Q` | Quit |

### Triage View

| Key | Action |
|-----|--------|
| `Space` | Toggle selection |
| `Enter` | Execute deletion (on button) |
| `i` | File / directory info panel |
| `D` | Space savings dashboard |
| `O` | Toggle sort order |
| `PgUp` / `PgDn` | Scroll page |
| `Home` / `End` | Jump to start / end |
| `Q` | Back |

### Scan Setup

| Key | Action |
|-----|--------|
| `Space` | Toggle directory |
| `A` | Select all |
| `N` | Deselect all |
| `O` | Toggle sort |
| `Enter` | Start scan |
| `Q` | Cancel |

## Project Structure

```
cloud_scythe/           # Main package
├── __init__.py
├── config.py           # Constants, enums, logging setup
├── utils.py            # Utility classes (UIUtils, FileEntry, Spinner)
├── engine.py           # rclone integration and scanning engine
├── model.py            # Data model for deduplication logic
├── tui.py              # Terminal User Interface
└── cli.py              # CLI argument parsing and entry point
tests/                  # Test suite
├── test_utils.py
├── test_model.py
└── test_engine.py
.github/workflows/
└── ci.yml              # CI pipeline (lint, test, security, release)
```

## Configuration

Key constants in `cloud_scythe/config.py`:

| Constant | Default | Description |
|----------|---------|-------------|
| `BASE_MAP_NAME` | `pcloud_map` | Prefix for generated map files |
| `AUDIT_LOG` | `pcloud_audit_log.csv` | Audit log file path |
| `PROTECTED_REGEX` | `^/(Backup\|DoNotDelete\|System\|.*\.config\|.*\.ssh)` | Paths protected from deletion |
| `MIN_RCLONE_VERSION` | `(1, 50, 0)` | Minimum required rclone version |
| `SECURE_FILE_MODE` | `0o600` | File permissions for generated files |

## Pipelines

The project includes a full CI/CD pipeline (`.github/workflows/ci.yml`):

- **Lint** — `ruff check` + `ruff format --check` + `mypy`
- **Test** — `pytest` across Python 3.10, 3.11, 3.12
- **Security** — `bandit` SAST + `pip-audit` dependency scanning
- **Release** — Automatic package build and GitHub Release on version tags

Pre-commit hooks (`.pre-commit-config.yaml`) enforce formatting and lint on every commit.

## License

Apache License 2.0 — see [LICENSE](LICENSE) for details.
