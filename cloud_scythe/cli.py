"""Command-line interface and entry point for Cloud Scythe Pro."""

import argparse
import curses
import json
import os
import sys

from cloud_scythe.config import (
    BASE_MAP_NAME,
    LATEST_MAP_SUFFIX,
    logger,
    setup_logging,
)
from cloud_scythe.engine import pCloudEngine
from cloud_scythe.model import AppModel
from cloud_scythe.tui import run_app


def parse_args() -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        prog="cloud-scythe",
        description=(
            "Cloud Scythe Pro — Find and eliminate duplicate files in cloud storage via rclone"
        ),
    )
    parser.add_argument(
        "--remote",
        default="",
        help="rclone remote name (e.g., 'pcloud:')",
    )
    parser.add_argument(
        "--map-file",
        default="",
        help="Path to a previously generated map JSON file",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help="Run in non-interactive mode (outputs JSON report)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview deletions without actually deleting",
    )
    parser.add_argument(
        "--auto-delete",
        choices=["oldest", "newest", "longest-path", "shortest-path"],
        default=None,
        help="Auto-delete strategy for headless mode",
    )
    parser.add_argument(
        "--output",
        default="",
        help="Output file for headless report (default: stdout)",
    )
    parser.add_argument(
        "--log-level",
        default="WARNING",
        choices=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
        help="Logging level (default: WARNING)",
    )
    parser.add_argument(
        "--log-file",
        default="cloud_scythe.log",
        help="Log file path (default: cloud_scythe.log)",
    )
    parser.add_argument(
        "--scan",
        action="store_true",
        help="Run a full scan in headless mode",
    )
    parser.add_argument(
        "--incremental",
        action="store_true",
        help="Run an incremental scan in headless mode",
    )
    parser.add_argument(
        "--dirs",
        nargs="*",
        default=None,
        help="Directories to scan (headless mode)",
    )
    return parser.parse_args()


def run_headless(args: argparse.Namespace) -> int:
    """Run in headless/non-interactive mode.

    Returns exit code (0 = success, 1 = error).
    """
    # Version check
    ok, msg = pCloudEngine.check_rclone_version()
    if not ok:
        logger.error("rclone check failed: %s", msg)
        return 1

    logger.info("rclone: %s", msg)

    engine = pCloudEngine(args.remote, dry_run=args.dry_run)

    # --- Scan phase ---
    if args.scan or args.incremental:
        if not args.remote:
            logger.error("--remote is required for scanning")
            return 1

        dirs = args.dirs or ["/"]

        def progress(p: str, f: int, m: str) -> None:
            logger.info("Scanning %s: %d files", p, f)

        if args.incremental:
            latest = f"{BASE_MAP_NAME}{LATEST_MAP_SUFFIX}"
            previous = ""
            if os.path.islink(latest):
                previous = os.readlink(latest)
            elif os.path.exists(latest):
                previous = latest
            result = engine.scan_incremental(dirs, previous, progress)
        else:
            result = engine.scan_batch(dirs, progress)

        if result:
            logger.error("Scan failed: %s", result)
            return 1

        args.map_file = engine.last_generated_map
        logger.info("Scan complete: %s", args.map_file)

    # --- Report phase ---
    if not args.map_file:
        logger.error("No map file specified. Use --map-file or --scan")
        return 1

    model = AppModel(args.map_file)
    ok, err = model.load_data(False)
    if not ok:
        logger.error("Failed to load map: %s", err)
        return 1

    report = model.generate_report()

    # --- Auto-delete phase ---
    if args.auto_delete:
        to_delete = _select_auto_delete(model, args.auto_delete)
        report["auto_delete_strategy"] = args.auto_delete
        report["to_delete"] = to_delete

        if to_delete and not args.dry_run:
            succeeded, failed = engine.delete_paths(to_delete)
            report["deleted"] = succeeded
            report["failed"] = failed
        elif to_delete:
            report["would_delete"] = to_delete

    # --- Output ---
    output = json.dumps(report, indent=2)
    if args.output:
        try:
            with open(args.output, "w") as f:
                f.write(output)
            logger.info("Report written to %s", args.output)
        except OSError as e:
            logger.error("Could not write to %s: %s", args.output, e)
            return 1
    else:
        print(output)

    return 0


def _select_auto_delete(model: AppModel, strategy: str) -> list[str]:
    """Select files to delete based on the given strategy.

    Strategies:
        oldest         — keep the newest copy
        newest         — keep the oldest copy
        longest-path   — keep the shortest path
        shortest-path  — keep the longest path
    """
    to_delete: list[str] = []
    for group in model.groups:
        if len(group) < 2:
            continue
        if strategy == "oldest":
            sorted_g = sorted(group, key=lambda x: x.mod_time or "")
            to_delete.extend(e.path for e in sorted_g[:-1])
        elif strategy == "newest":
            sorted_g = sorted(
                group,
                key=lambda x: x.mod_time or "",
                reverse=True,
            )
            to_delete.extend(e.path for e in sorted_g[:-1])
        elif strategy == "longest-path":
            sorted_g = sorted(
                group,
                key=lambda x: len(x.path),
                reverse=True,
            )
            to_delete.extend(e.path for e in sorted_g[:-1])
        elif strategy == "shortest-path":
            sorted_g = sorted(group, key=lambda x: len(x.path))
            to_delete.extend(e.path for e in sorted_g[:-1])
    return to_delete


def main() -> None:
    """Main entry point for Cloud Scythe Pro."""
    args = parse_args()
    setup_logging(level=args.log_level, log_file=args.log_file)

    if args.headless:
        sys.exit(run_headless(args))
    else:
        curses.wrapper(
            lambda stdscr: run_app(
                stdscr,
                dry_run=args.dry_run,
                remote=args.remote,
            )
        )


if __name__ == "__main__":
    main()
