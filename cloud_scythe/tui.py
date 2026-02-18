"""Terminal User Interface for Cloud Scythe Pro."""

import contextlib
import curses
import datetime
import glob
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from cloud_scythe.config import (
    BASE_MAP_NAME,
    LATEST_MAP_SUFFIX,
    SCAN_CHECKPOINT,
    SCAN_TEMP_DATA,
    SortMode,
    logger,
)
from cloud_scythe.engine import pCloudEngine
from cloud_scythe.model import AppModel
from cloud_scythe.utils import DirGroup, FileEntry, Spinner, UIUtils


class TerminatorTUI:
    """Main TUI application class."""

    def __init__(self, stdscr: "curses.window", dry_run: bool = False):
        self.screen = stdscr
        self.engine = pCloudEngine("", dry_run=dry_run)
        self.spinner = Spinner()
        self.dry_run = dry_run
        self._init_colors()

    def _init_colors(self) -> None:
        """Initialize curses color pairs."""
        curses.use_default_colors()
        curses.start_color()
        curses.init_pair(1, curses.COLOR_WHITE, -1)  # Normal
        curses.init_pair(2, curses.COLOR_BLACK, curses.COLOR_CYAN)  # Selected
        curses.init_pair(3, curses.COLOR_GREEN, -1)  # Success
        curses.init_pair(4, curses.COLOR_RED, -1)  # Danger
        curses.init_pair(5, curses.COLOR_YELLOW, -1)  # Headers
        curses.init_pair(6, curses.COLOR_WHITE, curses.COLOR_RED)  # Marked
        curses.init_pair(7, curses.COLOR_CYAN, -1)  # Info
        curses.curs_set(0)

    def draw_footer(self, text: str) -> None:
        """Draw footer status bar."""
        h, w = self.screen.getmaxyx()
        with contextlib.suppress(curses.error):
            self.screen.addstr(h - 1, 0, text.center(w - 1), curses.color_pair(2))

    def draw_header(self, title: str, row: int = 1, col: int = 2) -> None:
        """Draw header with optional dry-run prefix."""
        try:
            prefix = "[DRY RUN] " if self.dry_run else ""
            self.screen.addstr(row, col, f"{prefix}{title}", curses.A_BOLD)
        except curses.error:
            pass

    # ------------------------------------------------------------------ #
    #  Multi-remote selection
    # ------------------------------------------------------------------ #

    def select_remote(self) -> str | None:
        """Multi-remote selection screen."""
        remotes = self.engine.get_remotes()
        if not remotes:
            return None
        if len(remotes) == 1:
            return remotes[0]

        idx = 0
        while True:
            _h, _w = self.screen.getmaxyx()
            self.screen.erase()
            self.draw_header("SELECT REMOTE")
            for i, r in enumerate(remotes):
                style = curses.color_pair(2) if i == idx else curses.color_pair(1)
                with contextlib.suppress(curses.error):
                    self.screen.addstr(3 + i, 4, f" {r} ", style)
            self.draw_footer("[ENTER] Select | [Q] Back")
            k = self.screen.getch()
            if k == curses.KEY_UP:
                idx = max(0, idx - 1)
            elif k == curses.KEY_DOWN:
                idx = min(len(remotes) - 1, idx + 1)
            elif k == 10:
                return remotes[idx]
            elif k in (ord("q"), ord("Q")):
                return None

    # ------------------------------------------------------------------ #
    #  Historical map selection
    # ------------------------------------------------------------------ #

    def select_historical_map(self) -> str | None:
        """Select a previously generated map file."""
        idx, top = 0, 0
        while True:
            maps = sorted(
                [m for m in glob.glob("*.json") if not m.startswith(".")],
                key=os.path.getmtime,
                reverse=True,
            )
            if not maps:
                return None

            h, _w = self.screen.getmaxyx()
            max_r = h - 4
            self.screen.erase()
            self.draw_header("LOAD HISTORICAL MAP (Date DESC)")

            if idx < top:
                top = idx
            if idx >= top + max_r:
                top = idx - max_r + 1

            for i, m in enumerate(maps[top : top + max_r]):
                style = curses.color_pair(2) if (top + i) == idx else curses.color_pair(1)
                try:
                    m_t = datetime.datetime.fromtimestamp(os.path.getmtime(m)).strftime(
                        "%d-%m-%y %H:%M"
                    )
                except OSError:
                    m_t = "Unknown"
                with contextlib.suppress(curses.error):
                    self.screen.addstr(3 + i, 4, f"{m:<35} [{m_t}]", style)

            self.draw_footer("[ENTER] Load | [Q] Back | [PGUP/DN] Scroll | [HOME/END] Jump")
            k = self.screen.getch()
            if k == curses.KEY_UP:
                idx = max(0, idx - 1)
            elif k == curses.KEY_DOWN:
                idx = min(len(maps) - 1, idx + 1)
            elif k == 10:
                return maps[idx]
            elif k in (ord("q"), ord("Q")):
                return None
            elif k == curses.KEY_PPAGE:
                idx = max(0, idx - max_r)
            elif k == curses.KEY_NPAGE:
                idx = min(len(maps) - 1, idx + max_r)
            elif k == curses.KEY_HOME:
                idx = 0
            elif k == curses.KEY_END:
                idx = len(maps) - 1

    # ------------------------------------------------------------------ #
    #  Directory selection for scan
    # ------------------------------------------------------------------ #

    def select_dirs(self) -> list[str]:
        """Directory selection screen for scanning."""
        dirs_raw = self.engine.get_dirs()
        dirs: list[dict[str, Any]] = [{"p": d, "s": False, "sz": None, "raw": 0} for d in dirs_raw]
        idx, top = 0, 0
        sort_mode = SortMode.SIZE_DESC

        def bg_fetch() -> None:
            with ThreadPoolExecutor(max_workers=3) as ex:
                for d in dirs:

                    def task(o: dict = d) -> None:
                        res = self.engine.get_dir_stats(o["p"])
                        o["sz"] = res
                        o["raw"] = UIUtils.parse_size_to_bytes(res)

                    ex.submit(task)

        threading.Thread(target=bg_fetch, daemon=True).start()

        while True:
            h, w = self.screen.getmaxyx()
            max_r = h - 6
            self.screen.erase()
            self.screen.timeout(100)

            dirs.sort(
                key=lambda x: int(x["raw"]),  # type: ignore[arg-type]
                reverse=(sort_mode == SortMode.SIZE_DESC),
            )
            self.draw_header(f"SCAN SETUP (Size {sort_mode.label})")

            if idx < top:
                top = idx
            if idx >= top + max_r:
                top = idx - max_r + 1

            for i, d in enumerate(dirs[top : top + max_r]):
                chk = "[X]" if d["s"] else "[ ]"
                style = curses.color_pair(2) if (top + i) == idx else curses.color_pair(1)
                sz_str = str(d["sz"]) if d["sz"] else f"[{self.spinner.get()}]"
                with contextlib.suppress(curses.error):
                    self.screen.addstr(
                        3 + i,
                        2,
                        f"  {chk} {UIUtils.truncate(str(d['p']), w - 25):<40} {sz_str}",
                        style,
                    )

            self.draw_footer(
                "[SPACE] Toggle | [ENTER] Scan | [A] All | [N] None | [O] Sort | [Q] Exit"
            )
            k = self.screen.getch()
            if k == curses.KEY_UP:
                idx = max(0, idx - 1)
            elif k == curses.KEY_DOWN:
                idx = min(len(dirs) - 1, idx + 1)
            elif k in (ord("o"), ord("O")):
                sort_mode = sort_mode.toggle()
            elif k == ord(" "):
                dirs[idx]["s"] = not dirs[idx]["s"]
                idx = min(len(dirs) - 1, idx + 1)
            elif k in (ord("a"), ord("A")):
                for d in dirs:
                    d["s"] = True
            elif k in (ord("n"), ord("N")):
                for d in dirs:
                    d["s"] = False
            elif k == 10:
                return [str(d["p"]) for d in dirs if d["s"]] or ["/"]
            elif k in (ord("q"), ord("Q")):
                return []

    # ------------------------------------------------------------------ #
    #  Deletion confirmation
    # ------------------------------------------------------------------ #

    def confirm_deletion(
        self,
        paths: list[str],
        purge: bool = False,
    ) -> bool:
        """Show a confirmation screen before deletion; require typing YES."""
        action = "PURGE" if purge else "DELETE"
        h, w = self.screen.getmaxyx()
        self.screen.erase()
        self.draw_header(f"CONFIRM {action}", row=1)

        if self.dry_run:
            with contextlib.suppress(curses.error):
                self.screen.addstr(
                    2,
                    4,
                    "[DRY RUN - no files will actually be deleted]",
                    curses.color_pair(3),
                )

        with contextlib.suppress(curses.error):
            self.screen.addstr(
                3,
                4,
                f"About to {action.lower()} {len(paths)} item(s):",
                curses.color_pair(4) | curses.A_BOLD,
            )

        max_show = min(len(paths), h - 10)
        for i, p in enumerate(paths[:max_show]):
            with contextlib.suppress(curses.error):
                self.screen.addstr(
                    5 + i,
                    6,
                    UIUtils.truncate(p, w - 10),
                    curses.color_pair(4),
                )

        if len(paths) > max_show:
            with contextlib.suppress(curses.error):
                self.screen.addstr(
                    5 + max_show,
                    6,
                    f"... and {len(paths) - max_show} more",
                    curses.color_pair(5),
                )

        prompt_row = min(6 + max_show + 1, h - 3)
        with contextlib.suppress(curses.error):
            self.screen.addstr(
                prompt_row,
                4,
                "Type YES to confirm, or anything else to cancel: ",
                curses.A_BOLD,
            )

        curses.echo()
        curses.curs_set(1)
        try:
            user_input = self.screen.getstr(prompt_row, 54, 10).decode("utf-8").strip()
        except curses.error:
            user_input = ""
        curses.noecho()
        curses.curs_set(0)

        return user_input.upper() == "YES"

    # ------------------------------------------------------------------ #
    #  File / directory info panels
    # ------------------------------------------------------------------ #

    def show_file_info(self, entry: FileEntry) -> None:
        """Show detailed info panel for a file with preview."""
        while True:
            h, w = self.screen.getmaxyx()
            self.screen.erase()
            self.draw_header("FILE DETAILS")

            lines = [
                ("Path:", entry.path),
                ("Size:", UIUtils.format_size(entry.size)),
                ("Modified:", entry.mod_time or "Unknown"),
                ("MIME:", entry.mime_type or "Unknown"),
                ("SHA1:", entry.sha1 or "N/A"),
                ("MD5:", entry.md5 or "N/A"),
            ]
            for i, (label, value) in enumerate(lines):
                try:
                    self.screen.addstr(
                        3 + i,
                        4,
                        label,
                        curses.color_pair(7) | curses.A_BOLD,
                    )
                    self.screen.addstr(
                        3 + i,
                        16,
                        UIUtils.truncate(str(value), w - 20),
                    )
                except curses.error:
                    pass

            # Preview section
            preview_row = 3 + len(lines) + 1
            try:
                self.screen.addstr(
                    preview_row,
                    4,
                    "Preview:",
                    curses.color_pair(7) | curses.A_BOLD,
                )
                preview = self.engine.get_file_preview(
                    entry.path,
                    max_bytes=256,
                )
                max_preview = h - preview_row - 3
                for j, pline in enumerate(preview.splitlines()[:max_preview]):
                    self.screen.addstr(
                        preview_row + 1 + j,
                        6,
                        UIUtils.truncate(pline, w - 10),
                        curses.color_pair(1),
                    )
            except curses.error:
                pass

            self.draw_footer("[Q] Back")
            k = self.screen.getch()
            if k in (ord("q"), ord("Q"), 27):
                break

    def show_dir_info(self, dir_group: DirGroup) -> None:
        """Show info panel for a directory group entry."""
        while True:
            _h, w = self.screen.getmaxyx()
            self.screen.erase()
            self.draw_header("DIRECTORY DETAILS")

            lines = [
                ("Path:", dir_group.path),
                ("Size:", UIUtils.format_size(dir_group.size)),
                ("Files:", str(dir_group.count)),
            ]
            for i, (label, value) in enumerate(lines):
                try:
                    self.screen.addstr(
                        3 + i,
                        4,
                        label,
                        curses.color_pair(7) | curses.A_BOLD,
                    )
                    self.screen.addstr(
                        3 + i,
                        16,
                        UIUtils.truncate(str(value), w - 20),
                    )
                except curses.error:
                    pass

            self.draw_footer("[Q] Back")
            k = self.screen.getch()
            if k in (ord("q"), ord("Q"), 27):
                break

    # ------------------------------------------------------------------ #
    #  Space savings dashboard
    # ------------------------------------------------------------------ #

    def show_dashboard(
        self,
        model: AppModel,
        deleted: int = 0,
        freed: int = 0,
    ) -> None:
        """Show space savings dashboard with distribution chart."""
        while True:
            _h, w = self.screen.getmaxyx()
            self.screen.erase()
            self.draw_header("SPACE SAVINGS DASHBOARD")

            stats = model.get_stats()
            lines = [
                ("Total files scanned:", str(stats["total_files"])),
                ("Duplicate groups:", str(stats["total_groups"])),
                ("Potential savings:", stats["total_duplicate_size_fmt"]),
                ("Items selected:", str(stats["selected_count"])),
                ("Items deleted:", str(deleted)),
                ("Space freed:", UIUtils.format_size(freed)),
            ]
            for i, (label, value) in enumerate(lines):
                try:
                    self.screen.addstr(
                        3 + i,
                        4,
                        f"{label:<25}",
                        curses.color_pair(7),
                    )
                    self.screen.addstr(3 + i, 30, value, curses.A_BOLD)
                except curses.error:
                    pass

            # Bar chart: duplicate distribution by size bucket
            bar_start = 3 + len(lines) + 2
            with contextlib.suppress(curses.error):
                self.screen.addstr(
                    bar_start,
                    4,
                    "Duplicate distribution by size:",
                    curses.color_pair(5) | curses.A_BOLD,
                )

            buckets = {
                "<1MB": 0,
                "1-10MB": 0,
                "10-100MB": 0,
                "100MB-1GB": 0,
                ">1GB": 0,
            }
            for g in model.groups:
                s = g[0].size
                if s < 1024**2:
                    buckets["<1MB"] += 1
                elif s < 10 * 1024**2:
                    buckets["1-10MB"] += 1
                elif s < 100 * 1024**2:
                    buckets["10-100MB"] += 1
                elif s < 1024**3:
                    buckets["100MB-1GB"] += 1
                else:
                    buckets[">1GB"] += 1

            max_count = max(buckets.values()) if any(buckets.values()) else 1
            bar_width = max(w - 30, 10)
            for i, (bucket, count) in enumerate(buckets.items()):
                bar_len = int((count / max_count) * bar_width) if max_count > 0 else 0
                bar = "#" * bar_len
                with contextlib.suppress(curses.error):
                    self.screen.addstr(
                        bar_start + 1 + i,
                        4,
                        f"{bucket:>12} [{count:>4}] {bar}",
                        curses.color_pair(3),
                    )

            self.draw_footer("[Q] Back")
            k = self.screen.getch()
            if k in (ord("q"), ord("Q"), 27):
                break

    # ------------------------------------------------------------------ #
    #  Triage viewer (main file/directory explorer)
    # ------------------------------------------------------------------ #

    def triage_viewer(
        self,
        map_file: str,
        triage_mode: bool = False,
    ) -> None:
        """Main triage/duplicate viewer screen."""
        model = AppModel(map_file)
        ok, err = model.load_data(triage_mode)
        if not ok:
            logger.error("Failed to load data: %s", err)
            return

        idx, top = 0, 0
        deleted_count, freed_bytes = 0, 0

        while True:
            h, w = self.screen.getmaxyx()
            max_r = h - 6
            self.screen.erase()

            mode_label = "DIR" if triage_mode else "FILE"
            self.draw_header(f"TRIAGE ({mode_label} MODE - {model.sort_mode.label})")

            # Stats line
            stats = model.get_stats()
            with contextlib.suppress(curses.error):
                self.screen.addstr(
                    2,
                    2,
                    f"Groups: {stats['total_groups']} | "
                    f"Potential savings: {stats['total_duplicate_size_fmt']}"
                    f" | Selected: {stats['selected_count']}",
                    curses.color_pair(7),
                )

            if idx < top:
                top = idx
            if idx >= top + max_r:
                top = idx - max_r + 1

            for i, row in enumerate(model.flat_rows[top : top + max_r]):
                ri = top + i
                style = curses.color_pair(2) if ri == idx else curses.color_pair(1)
                try:
                    if row["t"] == "h":
                        self.screen.addstr(
                            4 + i,
                            2,
                            row["v"],
                            curses.color_pair(5),
                        )
                    elif row["t"] == "b":
                        self.screen.addstr(
                            4 + i,
                            2,
                            f" >> {row['v']} << ".center(w - 4),
                            style | curses.A_BOLD,
                        )
                    else:
                        p = row["v"].path
                        chk = "[X]" if p in model.selected_paths else "[ ]"
                        if p in model.selected_paths:
                            style = curses.color_pair(6)
                        if ri == idx:
                            style = curses.color_pair(2)
                        self.screen.addstr(
                            4 + i,
                            2,
                            f"  {chk} {UIUtils.truncate(p, w - 20)}",
                            style,
                        )
                except curses.error:
                    pass

            self.draw_footer(
                "[SPACE] Toggle | [i] Info | [D] Dashboard | [ENTER] Execute | [O] Sort | [Q] Exit"
            )
            k = self.screen.getch()
            if k in (ord("q"), ord("Q")):
                break
            elif k == curses.KEY_UP:
                idx = max(0, idx - 1)
            elif k == curses.KEY_DOWN:
                idx = min(len(model.flat_rows) - 1, idx + 1)
            elif k == curses.KEY_PPAGE:
                idx = max(0, idx - max_r)
            elif k == curses.KEY_NPAGE:
                idx = min(len(model.flat_rows) - 1, idx + max_r)
            elif k == curses.KEY_HOME:
                idx = 0
            elif k == curses.KEY_END:
                idx = len(model.flat_rows) - 1
            elif k in (ord("o"), ord("O")):
                model.sort_mode = model.sort_mode.toggle()
                model.load_data(triage_mode)
                idx = 0
            elif k in (ord("d"), ord("D")):
                self.show_dashboard(model, deleted_count, freed_bytes)
            elif k == ord(" "):
                r = model.flat_rows[idx]
                if r["t"] in ("f", "d"):
                    p = r["v"].path
                    if p in model.selected_paths:
                        model.selected_paths.remove(p)
                    else:
                        model.selected_paths.add(p)
                    idx = min(len(model.flat_rows) - 1, idx + 1)
            elif k in (ord("i"), ord("I")):
                r = model.flat_rows[idx]
                if r["t"] == "f":
                    self.show_file_info(r["v"])
                elif r["t"] == "d":
                    self.show_dir_info(r["v"])
            elif k == 10 and model.flat_rows[idx]["t"] == "b" and model.selected_paths:
                paths = list(model.selected_paths)
                if self.confirm_deletion(paths, purge=triage_mode):
                    succeeded, failed = self.engine.delete_paths(
                        paths,
                        purge=triage_mode,
                    )
                    deleted_count += len(succeeded)
                    # Estimate freed bytes from model data
                    for g in model.groups:
                        for e in g:
                            if e.path in succeeded:
                                freed_bytes += e.size
                    for dg in model.dir_groups:
                        for d in dg:
                            if d.path in succeeded:
                                freed_bytes += d.size
                    model.selected_paths.clear()
                    model.load_data(triage_mode)
                    idx = 0
                    if failed:
                        logger.warning(
                            "Failed to delete %d items",
                            len(failed),
                        )


# ====================================================================== #
#  Application entry & scan runners
# ====================================================================== #


def run_app(
    stdscr: "curses.window",
    dry_run: bool = False,
    remote: str = "",
) -> None:
    """Main TUI application loop."""
    # Startup rclone version check
    ok, msg = pCloudEngine.check_rclone_version()
    if not ok:
        try:
            stdscr.addstr(1, 2, f"ERROR: {msg}", curses.A_BOLD)
            stdscr.addstr(3, 2, "Press any key to exit...")
            stdscr.getch()
        except curses.error:
            pass
        return

    tui = TerminatorTUI(stdscr, dry_run=dry_run)
    if remote:
        tui.engine = pCloudEngine(remote, dry_run=dry_run)

    idx = 0
    opts = [
        "View Duplicates",
        "Directory Triage",
        "New Scan",
        "Incremental Scan",
        "Dashboard",
        "Clear Cache",
        "Exit",
    ]

    while True:
        _h, _w = stdscr.getmaxyx()
        stdscr.erase()
        tui.draw_header("CLOUD SCYTHE PRO")
        with contextlib.suppress(curses.error):
            stdscr.addstr(2, 4, f"rclone: {msg}", curses.color_pair(7))

        for i, o in enumerate(opts):
            style = curses.color_pair(2) if i == idx else curses.color_pair(1)
            with contextlib.suppress(curses.error):
                stdscr.addstr(4 + i, 4, f" {o} ", style)

        tui.draw_footer("[ENTER] Select | [Q] Quit Application")
        k = stdscr.getch()

        if k == curses.KEY_UP:
            idx = max(0, idx - 1)
        elif k == curses.KEY_DOWN:
            idx = min(len(opts) - 1, idx + 1)
        elif k in (ord("q"), ord("Q")):
            break
        elif k == 10:
            if idx == 0:  # View Duplicates
                m = tui.select_historical_map()
                if m:
                    tui.triage_viewer(m, False)
            elif idx == 1:  # Directory Triage
                m = tui.select_historical_map()
                if m:
                    tui.triage_viewer(m, True)
            elif idx == 2:  # New Scan
                selected_remote = remote or tui.select_remote()
                if selected_remote:
                    tui.engine = pCloudEngine(
                        selected_remote,
                        dry_run=dry_run,
                    )
                    ps = tui.select_dirs()
                    if ps:
                        _run_scan(tui, ps, stdscr)
            elif idx == 3:  # Incremental Scan
                selected_remote = remote or tui.select_remote()
                if selected_remote:
                    tui.engine = pCloudEngine(
                        selected_remote,
                        dry_run=dry_run,
                    )
                    ps = tui.select_dirs()
                    if ps:
                        _run_incremental_scan(tui, ps, stdscr)
            elif idx == 4:  # Dashboard
                m = tui.select_historical_map()
                if m:
                    model = AppModel(m)
                    model.load_data(False)
                    tui.show_dashboard(model)
            elif idx == 5:  # Clear Cache
                _clear_cache(stdscr, tui)
            elif idx == 6:  # Exit
                break


def _run_scan(
    tui: TerminatorTUI,
    paths: list[str],
    stdscr: "curses.window",
) -> None:
    """Execute a full scan with progress display."""
    stdscr.nodelay(True)
    h, w = stdscr.getmaxyx()
    win = curses.newwin(8, max(w - 10, 20), h // 2 - 4, 5)
    prog_data: dict = {"f": 0, "p": ""}

    def cb(p: str, f: int, m: str) -> None:
        prog_data["p"] = p
        prog_data["f"] = f

    t = threading.Thread(target=tui.engine.scan_batch, args=(paths, cb))
    t.start()

    while t.is_alive():
        try:
            win.erase()
            win.box()
            win.addstr(1, 2, f"SCANNING: {prog_data['f']} files", curses.A_BOLD)
            win.addstr(3, 2, UIUtils.truncate(prog_data["p"], max(w - 16, 5)))
            win.addstr(5, 2, "Press Q to pause...", curses.color_pair(5))
            win.refresh()
        except curses.error:
            pass
        k = stdscr.getch()
        if k in (ord("q"), ord("Q")):
            tui.engine.abort()
        time.sleep(0.1)

    t.join()
    stdscr.nodelay(False)

    if tui.engine.last_generated_map:
        tui.triage_viewer(tui.engine.last_generated_map, False)


def _run_incremental_scan(
    tui: TerminatorTUI,
    paths: list[str],
    stdscr: "curses.window",
) -> None:
    """Execute an incremental scan against the latest map."""
    latest = f"{BASE_MAP_NAME}{LATEST_MAP_SUFFIX}"
    previous = ""
    if os.path.islink(latest):
        previous = os.readlink(latest)
    elif os.path.exists(latest):
        previous = latest

    stdscr.nodelay(True)
    h, w = stdscr.getmaxyx()
    win = curses.newwin(8, max(w - 10, 20), h // 2 - 4, 5)
    prog_data: dict = {"f": 0, "p": ""}

    def cb(p: str, f: int, m: str) -> None:
        prog_data["p"] = p
        prog_data["f"] = f

    t = threading.Thread(
        target=tui.engine.scan_incremental,
        args=(paths, previous, cb),
    )
    t.start()

    while t.is_alive():
        try:
            win.erase()
            win.box()
            win.addstr(
                1,
                2,
                f"INCREMENTAL SCAN: {prog_data['f']} files",
                curses.A_BOLD,
            )
            win.addstr(3, 2, UIUtils.truncate(prog_data["p"], max(w - 16, 5)))
            win.addstr(5, 2, "Press Q to pause...", curses.color_pair(5))
            win.refresh()
        except curses.error:
            pass
        k = stdscr.getch()
        if k in (ord("q"), ord("Q")):
            tui.engine.abort()
        time.sleep(0.1)

    t.join()
    stdscr.nodelay(False)

    if tui.engine.last_generated_map:
        tui.triage_viewer(tui.engine.last_generated_map, False)


def _clear_cache(stdscr: "curses.window", tui: TerminatorTUI) -> None:
    """Clear temporary scan files."""
    removed = 0
    for f in [SCAN_CHECKPOINT, SCAN_TEMP_DATA]:
        try:
            if os.path.exists(f):
                os.remove(f)
                removed += 1
        except OSError as e:
            logger.warning("Could not remove %s: %s", f, e)

    h, w = stdscr.getmaxyx()
    try:
        stdscr.addstr(
            h // 2,
            max(w // 2 - 15, 0),
            f"Cleared {removed} cache file(s)",
            curses.A_BOLD,
        )
        stdscr.refresh()
    except curses.error:
        pass
    time.sleep(1)
