#!/usr/bin/env python3
import curses
import json
import os
import subprocess
import sys
import re
import datetime
import threading
import time
import shutil
import glob
import argparse
from concurrent.futures import ThreadPoolExecutor
from typing import List, Dict, Any, Tuple, Optional, Set
from collections import defaultdict

# --- CONFIGURATION ---
BASE_MAP_NAME = 'pcloud_map'
SCAN_CHECKPOINT = '.pcloud_scan_checkpoint'
SCAN_TEMP_DATA = '.pcloud_scan_data.tmp'
AUDIT_LOG = 'pcloud_audit_log.csv'
PROTECTED_REGEX = re.compile(r'^/(Backup|DoNotDelete|System|.*\.config|.*\.ssh)', re.I)

class UIUtils:
    @staticmethod
    def format_size(size: int) -> str:
        for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
            if size < 1024: return f"{size:.2f}{unit}"
            size /= 1024
        return f"{size:.2f}PB"

    @staticmethod
    def parse_size_to_bytes(size_str: str) -> int:
        if not size_str or size_str in ['...', 'Error', 'Unknown']: return 0
        units = {"B": 1, "KB": 1024, "MB": 1024**2, "GB": 1024**3, "TB": 1024**4, "PB": 1024**5}
        match = re.match(r"(\d+\.?\d*)([A-Z]+)", size_str.strip())
        if match:
            num, unit = match.groups()
            return int(float(num) * units.get(unit, 1))
        return 0

    @staticmethod
    def truncate(text: str, max_len: int) -> str:
        if max_len <= 5: return "..."
        return (text[:(max_len//2)-2] + "..." + text[-(max_len//2)+1:]) if len(text) > max_len else text.ljust(max_len)

    @staticmethod
    def normalize_path(path: str, parent: str = "/") -> str:
        if path.startswith('/'): 
            full = path
        else:
            p, f = parent.strip('/'), path.strip('/')
            full = f"/{p}/{f}" if p else f"/{f}"
        return re.sub(r'/+', '/', full).rstrip('/') if full != '/' else '/'

class Spinner:
    def __init__(self):
        self.chars = ['|', '/', '-', '\\']
    def get(self):
        return self.chars[int(time.time() * 8) % 4]

# --- ENGINE ---
class pCloudEngine:
    def __init__(self, remote: str):
        self.remote = remote.strip().rstrip(':') + ':' if remote else ""
        self._abort_event = threading.Event()
        self.current_folder, self.files_found = "", 0
        self.last_generated_map = ""

    def get_remotes(self) -> List[str]:
        try:
            res = subprocess.run(['rclone', 'listremotes'], capture_output=True, text=True, check=True)
            return [line.strip() for line in res.stdout.splitlines() if line.strip()]
        except: return []

    def get_dirs(self) -> List[str]:
        try:
            res = subprocess.run(['rclone', 'lsf', '--dirs-only', self.remote], capture_output=True, text=True, timeout=15)
            return ["/"] + [UIUtils.normalize_path(d) for d in res.stdout.splitlines() if d.strip()]
        except: return ["/"]

    def get_dir_stats(self, dir_path: str) -> str:
        target = self.remote + (dir_path.lstrip('/') if dir_path != "/" else "")
        for attempt in range(5):
            try:
                res = subprocess.run(['rclone', 'size', '--json', target], capture_output=True, text=True, timeout=30)
                if res.returncode == 0:
                    return UIUtils.format_size(json.loads(res.stdout)['bytes'])
            except:
                time.sleep(0.5 * (attempt + 1))
        return "Error"

    def scan_batch(self, sub_paths: List[str], progress_cb) -> Optional[str]:
        self._abort_event.clear()
        SCAN_CHECKPOINT = '.pcloud_scan_checkpoint'
        finished = set()
        if os.path.exists(SCAN_CHECKPOINT):
            with open(SCAN_CHECKPOINT, 'r') as f:
                finished = set(line.strip() for line in f if line.strip())
        
        mode = 'a' if os.path.exists(SCAN_TEMP_DATA) else 'w'
        with open(SCAN_TEMP_DATA, mode) as data_out:
            for folder in sub_paths:
                if self._abort_event.is_set(): break
                self.current_folder = UIUtils.normalize_path(folder)
                if self.current_folder in finished: continue
                target = self.remote + (self.current_folder.lstrip('/') if self.current_folder != "/" else "")
                cmd = ['rclone', 'lsjson', '-R', '--hash', '--files-only', target]
                try:
                    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                    while True:
                        if self._abort_event.is_set():
                            proc.terminate()
                            return "Paused"
                        line = proc.stdout.readline()
                        if not line and proc.poll() is not None: break
                        if line:
                            if '"Path"' in line:
                                self.files_found += 1
                                try:
                                    item = json.loads(line.strip().rstrip(',')) if line.strip().endswith(',') else json.loads(line)
                                    item['Path'] = UIUtils.normalize_path(item['Path'], self.current_folder)
                                    data_out.write(json.dumps(item) + '\n')
                                except: pass
                            progress_cb(self.current_folder, self.files_found, "API: Scanning...")
                    if proc.returncode == 0:
                        with open(SCAN_CHECKPOINT, 'a') as cp: cp.write(self.current_folder + '\n')
                        finished.add(self.current_folder)
                except: return "Subprocess Error"
        
        if not self._abort_event.is_set():
            self.last_generated_map = self._compile_final()
            return None
        return "Incomplete"

    def _compile_final(self) -> str:
        if not os.path.exists(SCAN_TEMP_DATA): return ""
        final, seen = [], set()
        with open(SCAN_TEMP_DATA, 'r') as f:
            for line in f:
                try:
                    item = json.loads(line)
                    if item['Path'] not in seen:
                        final.append(item)
                        seen.add(item['Path'])
                except: continue
        d_str = datetime.datetime.now().strftime("%d-%m-%y")
        map_path = f"{BASE_MAP_NAME}_{d_str}.json"
        c = 1
        while os.path.exists(map_path):
            map_path = f"{BASE_MAP_NAME}_{d_str}_{c}.json"
            c += 1
        with open(map_path, 'w') as f: json.dump(final, f)
        shutil.copyfile(map_path, f"{BASE_MAP_NAME}_latest.json")
        for f in ['.pcloud_scan_checkpoint', SCAN_TEMP_DATA]:
            if os.path.exists(f): os.remove(f)
        return map_path

# --- MODEL ---
class AppModel:
    def __init__(self, map_file: str):
        self.map_file, self.groups, self.selected_paths = map_file, [], set()
        self.dir_groups, self.flat_rows, self.sort_mode = [], [], "SIZE_DESC"

    def load_data(self, triage_mode: bool = False) -> Tuple[bool, str]:
        if not os.path.exists(self.map_file): return False, "MISSING_MAP"
        try:
            with open(self.map_file, 'r') as f: data = json.load(f)
            if triage_mode:
                return self._process_dir_triage(data)
            return self._process_file_duplicates(data)
        except: return False, "CORRUPT_JSON"

    def _process_file_duplicates(self, data: List[Dict]) -> Tuple[bool, str]:
        raw = {}
        for item in data:
            h = item.get('Hashes', {}).get('sha1') or item.get('Hashes', {}).get('md5')
            if h: raw.setdefault((h, item['Size']), []).append(item)
        self.groups = [sorted(g, key=lambda x: len(x['Path'])) for g in raw.values() if len(g) > 1]
        self.groups.sort(key=lambda x: x[0]['Size'], reverse=(self.sort_mode == "SIZE_DESC"))
        self.reflow_files(); return True, ""

    def _process_dir_triage(self, data: List[Dict]) -> Tuple[bool, str]:
        dir_contents = defaultdict(list)
        for item in data: dir_contents[os.path.dirname(item['Path'])].append(item)
        sig_groups = defaultdict(list)
        for d, files in dir_contents.items():
            sig = hash(tuple(sorted([(os.path.basename(f['Path']), f['Size'], f.get('Hashes', {}).get('sha1', '')) for f in files])))
            size = sum(f['Size'] for f in files)
            sig_groups[sig].append({'path': d, 'size': size, 'count': len(files)})
        self.dir_groups = [sorted(g, key=lambda x: len(x['path'])) for g in sig_groups.values() if len(g) > 1]
        self.dir_groups.sort(key=lambda x: x[0]['size'], reverse=(self.sort_mode == "SIZE_DESC"))
        self.reflow_dirs(); return True, ""

    def reflow_files(self):
        self.flat_rows = []
        for g in self.groups:
            self.flat_rows.append({'t': 'h', 'v': f"Group: {UIUtils.format_size(g[0]['Size'])}"})
            for f in g: self.flat_rows.append({'t': 'f', 'v': f})
        self.flat_rows.append({'t': 'b', 'v': "EXECUTE DELETION"})

    def reflow_dirs(self):
        self.flat_rows = []
        for g in self.dir_groups:
            self.flat_rows.append({'t': 'h', 'v': f"Dir Group: {UIUtils.format_size(g[0]['size'])} ({g[0]['count']} files)"})
            for d in g: self.flat_rows.append({'t': 'd', 'v': d})
        self.flat_rows.append({'t': 'b', 'v': "EXECUTE DIRECTORY DELETION"})

# --- TUI ---
class TerminatorTUI:
    def __init__(self, stdscr):
        self.screen, self.engine, self.spinner = stdscr, pCloudEngine(""), Spinner()
        self._init_colors()

    def _init_colors(self):
        curses.use_default_colors(); curses.start_color()
        curses.init_pair(1, curses.COLOR_WHITE, -1)     
        curses.init_pair(2, curses.COLOR_BLACK, curses.COLOR_CYAN) 
        curses.init_pair(5, curses.COLOR_YELLOW, -1)    
        curses.init_pair(6, curses.COLOR_WHITE, curses.COLOR_RED) 
        curses.curs_set(0)

    def draw_footer(self, text: str):
        h, w = self.screen.getmaxyx()
        try:
            # Respect w-1 to prevent ERR on bottom-right corner
            self.screen.addstr(h-1, 0, text.center(w-1), curses.color_pair(2))
        except curses.error: pass

    def select_historical_map(self) -> Optional[str]:
        idx, top = 0, 0
        while True:
            maps = sorted([m for m in glob.glob("*.json") if not m.startswith('.')], key=os.path.getmtime, reverse=True)
            if not maps: return None
            h, w = self.screen.getmaxyx(); max_r = h - 4; self.screen.erase()
            self.screen.addstr(1, 2, "LOAD HISTORICAL MAP (Date DESC)", curses.A_BOLD)
            if idx < top: top = idx
            if idx >= top + max_r: top = idx - max_r + 1
            for i, m in enumerate(maps[top:top+max_r]):
                style = curses.color_pair(2) if (top+i) == idx else curses.color_pair(1)
                m_t = datetime.datetime.fromtimestamp(os.path.getmtime(m)).strftime('%d-%m-%y %H:%M')
                self.screen.addstr(3+i, 4, f"{m:<35} [{m_t}]", style)
            self.draw_footer("[ENTER] Load | [Q] Back | [PGUP/DN] Scroll | [HOME/END] Jump")
            k = self.screen.getch()
            if k == curses.KEY_UP: idx = max(0, idx-1)
            elif k == curses.KEY_DOWN: idx = min(len(maps)-1, idx+1)
            elif k == 10: return maps[idx]
            elif k in [ord('q'), ord('Q')]: return None
            elif k == curses.KEY_PPAGE: idx = max(0, idx - max_r)
            elif k == curses.KEY_NPAGE: idx = min(len(maps)-1, idx + max_r)

    def select_dirs(self) -> List[str]:
        dirs_raw = self.engine.get_dirs()
        dirs = [{'p': d, 's': False, 'sz': None, 'raw': 0} for d in dirs_raw]
        idx, top, sort_mode = 0, 0, "SIZE_DESC"
        def bg():
            with ThreadPoolExecutor(max_workers=3) as ex:
                for d in dirs:
                    def t(o=d): 
                        res = self.engine.get_dir_stats(o['p'])
                        o['sz'] = res; o['raw'] = UIUtils.parse_size_to_bytes(res)
                    ex.submit(t)
        threading.Thread(target=bg, daemon=True).start()
        while True:
            h, w = self.screen.getmaxyx(); max_r = h - 6; self.screen.erase(); self.screen.timeout(100)
            dirs.sort(key=lambda x: x['raw'], reverse=(sort_mode == "SIZE_DESC"))
            self.screen.addstr(1, 2, f"SCAN SETUP (Size {'DESC' if sort_mode == 'SIZE_DESC' else 'ASC'})", curses.A_BOLD)
            if idx < top: top = idx
            if idx >= top + max_r: top = idx - max_r + 1
            for i, d in enumerate(dirs[top:top+max_r]):
                chk = "[X]" if d['s'] else "[ ]"
                style = curses.color_pair(2) if (top+i) == idx else curses.color_pair(1)
                sz_str = d['sz'] if d['sz'] else f"[{self.spinner.get()}]"
                self.screen.addstr(3+i, 2, f"  {chk} {UIUtils.truncate(d['p'], w-25):<40} {sz_str}", style)
            self.draw_footer("[SPACE] Toggle | [ENTER] Scan | [A] Select All | [O] Sort | [Q] Exit")
            k = self.screen.getch()
            if k == curses.KEY_UP: idx = max(0, idx-1)
            elif k == curses.KEY_DOWN: idx = min(len(dirs)-1, idx+1)
            elif k in [ord('o'), ord('O')]: sort_mode = "SIZE_ASC" if sort_mode == "SIZE_DESC" else "SIZE_DESC"
            elif k == ord(' '): 
                dirs[idx]['s'] = not dirs[idx]['s']
                idx = min(len(dirs)-1, idx+1)
            elif k == 10: return [d['p'] for d in dirs if d['s']] or ["/"]
            elif k in [ord('q'), ord('Q')]: return []

    def triage_viewer(self, map_file: str, triage_mode: bool = False):
        model = AppModel(map_file)
        model.load_data(triage_mode)
        idx, top = 0, 0
        while True:
            h, w = self.screen.getmaxyx(); max_r = h - 5; self.screen.erase()
            self.screen.addstr(1, 2, f"TRIAGE ({'DIR' if triage_mode else 'FILE'} MODE - {model.sort_mode})", curses.A_BOLD)
            if idx < top: top = idx
            if idx >= top + max_r: top = idx - max_r + 1
            for i, row in enumerate(model.flat_rows[top:top+max_r]):
                style = curses.color_pair(2) if (top+i) == idx else curses.color_pair(1)
                if row['t'] == 'h': self.screen.addstr(3+i, 2, row['v'], curses.color_pair(5))
                elif row['t'] == 'b': self.screen.addstr(3+i, 2, f" >> {row['v']} << ".center(w-4), style | curses.A_BOLD)
                else:
                    p = row['v']['path'] if triage_mode else row['v']['Path']
                    chk = "[X]" if p in model.selected_paths else "[ ]"
                    if p in model.selected_paths: style = curses.color_pair(6)
                    if top+i == idx: style = curses.color_pair(2)
                    self.screen.addstr(3+i, 2, f"  {chk} {UIUtils.truncate(p, w-20)}", style)
            self.draw_footer("[SPACE] Toggle | [i] Info | [ENTER] Execute | [O] Sort | [Q] Exit")
            k = self.screen.getch()
            if k in [ord('q'), ord('Q')]: break
            elif k == curses.KEY_UP: idx = max(0, idx-1)
            elif k == curses.KEY_DOWN: idx = min(len(model.flat_rows)-1, idx+1)
            elif k in [ord('o'), ord('O')]:
                model.sort_mode = "SIZE_ASC" if model.sort_mode == "SIZE_DESC" else "SIZE_DESC"
                model.load_data(triage_mode); idx = 0
            elif k == ord(' '):
                r = model.flat_rows[idx]
                if r['t'] in ['f', 'd']:
                    p = r['v']['path'] if triage_mode else r['v']['Path']
                    if p in model.selected_paths:
                        model.selected_paths.remove(p)
                    else:
                        model.selected_paths.add(p)
                    idx = min(len(model.flat_rows)-1, idx+1)
            elif k == 10 and model.flat_rows[idx]['t'] == 'b':
                if model.selected_paths:
                    for p in model.selected_paths: subprocess.run(['rclone', 'purge' if triage_mode else 'delete', self.engine.remote + p.lstrip('/')])
                    model.selected_paths.clear(); model.load_data(triage_mode)

def run_app(stdscr):
    tui = TerminatorTUI(stdscr)
    idx = 0
    while True:
        h, w = stdscr.getmaxyx(); stdscr.erase()
        stdscr.addstr(1, 2, "CLOUD SCYTHE PRO", curses.A_BOLD)
        opts = ["View Duplicates", "Directory Triage", "New Scan", "Clear Cache", "Exit"]
        for i, o in enumerate(opts):
            style = curses.color_pair(2) if i == idx else curses.color_pair(1)
            stdscr.addstr(3+i, 4, f" {o} ", style)
        tui.draw_footer("[ENTER] Select | [Q] Quit Application")
        k = stdscr.getch()
        if k == curses.KEY_UP: idx = max(0, idx-1)
        elif k == curses.KEY_DOWN: idx = min(len(opts)-1, idx+1)
        elif k in [ord('q'), ord('Q')]: break
        elif k == 10:
            if idx == 0:
                m = tui.select_historical_map()
                if m: tui.triage_viewer(m, False)
            elif idx == 1:
                m = tui.select_historical_map()
                if m: tui.triage_viewer(m, True)
            elif idx == 2:
                rems = tui.engine.get_remotes()
                if rems:
                    tui.engine.remote = rems[0]; ps = tui.select_dirs()
                    if ps:
                        tui.screen.nodelay(True); h, w = tui.screen.getmaxyx(); win = curses.newwin(8, w-10, h//2-4, 5)
                        prog_data = {"f": 0, "p": ""}
                        def cb(p, f, m):
                            prog_data["p"] = p
                            prog_data["f"] = f
                        t = threading.Thread(target=tui.engine.scan_batch, args=(ps, cb)); t.start()
                        while t.is_alive():
                            win.erase(); win.box(); win.addstr(1, 2, f"SCANNING: {prog_data['f']} files", curses.A_BOLD)
                            win.addstr(3, 2, UIUtils.truncate(prog_data['p'], w-16)); win.refresh(); time.sleep(0.1)
                        t.join(); tui.screen.nodelay(False); tui.triage_viewer(tui.engine.last_generated_map, True)
            elif idx == 4: break

if __name__ == "__main__":
    curses.wrapper(run_app)