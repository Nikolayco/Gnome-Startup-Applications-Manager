#!/usr/bin/env python3
import configparser
import datetime
import gettext
import glob
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import uuid

APP_ID = "io.github.nikolayco.StartupManager"
AUTOSTART_DIR = os.path.expanduser("~/.config/autostart")
SYS_AUTOSTART_DIR = "/etc/xdg/autostart"
DATA_DIR = os.path.expanduser("~/.local/share/Gnome-Startup-Applications-Manager")
CUSTOM_SCRIPTS_DIR = os.path.join(DATA_DIR, "scripts")
PRESERVED_SCRIPTS_DIR = os.path.expanduser("~/.local/share/autostart-scripts")
APP_ICON = "system-run"
SYSTEMD_USER_DIR = os.path.expanduser("~/.config/systemd/user")
TRAY_AUTOSTART_FILENAME = "gsam-tray.desktop"

RUNTIME_REPO_PATHS = (
    "baslangic-yoneticisi.py",
    "baslangic-yoneticisi.desktop",
    "install.sh",
    "uninstall.sh",
    "locale",
)


def _iter_runtime_files(repo_dir, script_path):
    files = []
    for rel in RUNTIME_REPO_PATHS:
        target = os.path.join(repo_dir, rel)
        if os.path.isfile(target):
            files.append(target)
        elif os.path.isdir(target):
            for root, _dirs, fnames in os.walk(target):
                for fn in fnames:
                    files.append(os.path.join(root, fn))
    if script_path and os.path.isfile(script_path) and script_path not in files:
        files.append(script_path)
    return files


def compute_version(repo_dir=None, script_path=None):
    """Compute vYYMMDD.HHMMSS across all runtime files in the repository."""
    if script_path is None:
        script_path = os.path.abspath(__file__)
    if repo_dir is None:
        repo_dir = os.path.dirname(script_path)

    runtime_files = _iter_runtime_files(repo_dir, script_path)
    existing_rels = [
        rel for rel in RUNTIME_REPO_PATHS
        if os.path.exists(os.path.join(repo_dir, rel))
    ]

    mtime = None
    try:
        git_check = subprocess.run(
            ["git", "rev-parse", "--is-inside-work-tree"],
            capture_output=True, text=True, cwd=repo_dir, timeout=2,
        )
        if git_check.returncode == 0 and existing_rels:
            status = subprocess.run(
                ["git", "status", "--porcelain", "--", *existing_rels],
                capture_output=True, text=True, cwd=repo_dir, timeout=2,
            )
            if status.returncode == 0 and status.stdout.strip():
                if runtime_files:
                    mtime = max(os.path.getmtime(p) for p in runtime_files)
            else:
                res = subprocess.run(
                    ["git", "log", "-1", "--format=%ct", "--", *existing_rels],
                    capture_output=True, text=True, cwd=repo_dir, timeout=2,
                )
                if res.returncode == 0 and res.stdout.strip():
                    mtime = int(res.stdout.strip())
    except Exception:
        mtime = None

    if mtime is None:
        try:
            if runtime_files:
                mtime = max(os.path.getmtime(p) for p in runtime_files)
            else:
                mtime = os.path.getmtime(script_path)
        except Exception:
            return "Unknown"

    try:
        return datetime.datetime.fromtimestamp(mtime).strftime("v%y%m%d.%H%M%S")
    except Exception:
        return "Unknown"


VERSION = "AUTO_VERSION"
if VERSION == "AUTO_VERSION":
    VERSION = compute_version()


def detect_language(env=None):
    """Resolve user language ('tr', 'ru', 'bg', or 'en') from standard POSIX env vars."""
    if env is None:
        env = os.environ
    for key in ("LC_ALL", "LC_MESSAGES", "LANGUAGE", "LANG"):
        raw = (env.get(key) or "").strip()
        if not raw:
            continue
        first = raw.split(":")[0].strip()
        first = first.split("@")[0].split(".")[0].split("_")[0].lower()
        if first in ("c", "posix", ""):
            continue
        if first in ("tr", "ru", "bg", "en"):
            return first
        return "en"
    return "en"


_LANG = detect_language()

_GETTEXT_DOMAIN = "gnome-startup-manager"
_SCRIPT_LOCALE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "locale")
_SHARE_LOCALE_DIR = os.path.join(DATA_DIR, "locale")
_LOCALE_DIR = _SCRIPT_LOCALE_DIR if os.path.isdir(_SCRIPT_LOCALE_DIR) else _SHARE_LOCALE_DIR
_GETTEXT_LANG = _LANG if _LANG in ("ru", "bg") else "en"
try:
    _translation = gettext.translation(_GETTEXT_DOMAIN, localedir=_LOCALE_DIR, languages=[_GETTEXT_LANG], fallback=True)
except Exception:
    _translation = gettext.NullTranslations()


def _(text):
    if _LANG == "tr":
        return text
    return _translation.gettext(text)


def encode_desktop_value(text):
    """Escape a value for storage in a single-line custom .desktop key."""
    return text.replace("\\", "\\\\").replace("\n", "\\n")


def decode_desktop_value(text):
    """Reverse encode_desktop_value()."""
    out = []
    i = 0
    while i < len(text):
        if text[i] == "\\" and i + 1 < len(text):
            nxt = text[i + 1]
            if nxt == "n":
                out.append("\n")
                i += 2
                continue
            if nxt == "\\":
                out.append("\\")
                i += 2
                continue
        out.append(text[i])
        i += 1
    return "".join(out)


def unwrap_gsam_autostart_entries(autostart_dir=None, scripts_dir=None, preserved_scripts_dir=None):
    """Convert GSAM-wrapped user .desktop files back to standalone XDG entries
    before uninstallation so user startup items keep working without runner.py."""
    autostart_dir = autostart_dir or AUTOSTART_DIR
    scripts_dir = os.path.abspath(scripts_dir or CUSTOM_SCRIPTS_DIR)
    preserved_scripts_dir = preserved_scripts_dir or PRESERVED_SCRIPTS_DIR

    if not os.path.isdir(autostart_dir):
        return 0

    for gsam_own in glob.glob(os.path.join(autostart_dir, "gsam-*.desktop")):
        try:
            os.remove(gsam_own)
        except OSError:
            pass

    unwrapped = 0
    for path in glob.glob(os.path.join(autostart_dir, "*.desktop")):
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                lines = f.readlines()
        except OSError:
            continue

        gsam_cmd = None
        gsam_term = False
        for line in lines:
            s = line.strip()
            if s.startswith("X-GSAM-Cmd="):
                gsam_cmd = decode_desktop_value(s.split("=", 1)[1])
            elif s.startswith("X-GSAM-Terminal="):
                gsam_term = (s.split("=", 1)[1].strip().lower() == "true")

        if gsam_cmd is None:
            continue

        cmd_stripped = gsam_cmd.strip().strip('"').strip("'")
        if os.path.abspath(cmd_stripped).startswith(scripts_dir + os.sep) and os.path.isfile(cmd_stripped):
            base = os.path.basename(cmd_stripped)
            if base not in ("runner.py", "minimize_wrapper.sh"):
                os.makedirs(preserved_scripts_dir, exist_ok=True)
                dest = os.path.join(preserved_scripts_dir, base)
                shutil.copy2(cmd_stripped, dest)
                os.chmod(dest, 0o755)
                gsam_cmd = shlex.quote(dest) if " " in dest else dest

        if re.search(r"[\n|&;<>()$`~*?\[\]{}]", gsam_cmd):
            exec_val = f"bash -c {shlex.quote(gsam_cmd)}"
        else:
            exec_val = gsam_cmd
        encoded_exec_val = encode_desktop_value(exec_val.replace("%", "%%"))

        new_lines = []
        wrote_exec = False
        wrote_term = False
        in_desktop_entry = False
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("[") and stripped.endswith("]"):
                if in_desktop_entry:
                    if not wrote_exec:
                        new_lines.append(f"Exec={encoded_exec_val}\n")
                        wrote_exec = True
                    if not wrote_term:
                        new_lines.append(f"Terminal={'true' if gsam_term else 'false'}\n")
                        wrote_term = True
                in_desktop_entry = (stripped == "[Desktop Entry]")
                new_lines.append(line)
                continue
            if in_desktop_entry:
                if stripped.startswith(("X-GSAM-Cmd=", "X-GSAM-Terminal=", "X-GSAM-TermSize=")):
                    continue
                if stripped.startswith("Exec="):
                    new_lines.append(f"Exec={encoded_exec_val}\n")
                    wrote_exec = True
                    continue
                if stripped.lower().startswith("terminal="):
                    new_lines.append(f"Terminal={'true' if gsam_term else 'false'}\n")
                    wrote_term = True
                    continue
            new_lines.append(line)

        if not wrote_exec:
            new_lines.append(f"Exec={encoded_exec_val}\n")
        if not wrote_term:
            new_lines.append(f"Terminal={'true' if gsam_term else 'false'}\n")

        try:
            with open(path, "w", encoding="utf-8") as f:
                f.writelines(new_lines)
            unwrapped += 1
        except OSError:
            continue

    return unwrapped


def _run_tray_helper_process():
    """Isolated child process hosting Gtk 3.0 tray icon via AyatanaAppIndicator3,
    AppIndicator3, or Linux Mint's built-in XApp.StatusIcon without conflicting
    with GTK 4 in the main UI process."""
    try:
        import gi as _gi
        _gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk as Gtk3, GLib as GLib3
    except Exception:
        return 2

    backend = None
    indicator = None
    xapp_icon = None

    for mod_name in ("AyatanaAppIndicator3", "AppIndicator3"):
        try:
            _gi.require_version(mod_name, "0.1")
            IndicatorMod = getattr(__import__("gi.repository", fromlist=[mod_name]), mod_name)
            indicator = IndicatorMod.Indicator.new(
                "gnome-startup-manager-indicator",
                APP_ICON,
                IndicatorMod.IndicatorCategory.APPLICATION_STATUS,
            )
            indicator.set_status(IndicatorMod.IndicatorStatus.PASSIVE)
            backend = ("appindicator", IndicatorMod)
            break
        except Exception:
            continue

    if backend is None:
        try:
            _gi.require_version("XApp", "1.0")
            from gi.repository import XApp
            xapp_icon = XApp.StatusIcon()
            xapp_icon.set_icon_name(APP_ICON)
            xapp_icon.set_visible(False)
            backend = ("xapp", XApp)
        except Exception:
            return 2

    def emit(payload):
        try:
            sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
            sys.stdout.flush()
        except Exception:
            Gtk3.main_quit()

    if xapp_icon is not None:
        try:
            xapp_icon.connect("activate", lambda *_a: emit({"event": "show"}))
        except Exception:
            pass

    def build_menu(labels, items):
        menu = Gtk3.Menu()
        title_item = Gtk3.MenuItem(label=labels.get("quick_launch", "-- Quick Launch --"))
        title_item.set_sensitive(False)
        menu.append(title_item)

        if items:
            for entry in items:
                mi = Gtk3.MenuItem(label=entry.get("name", ""))
                entry_id = entry.get("id", "")
                mi.connect("activate", lambda _w, eid=entry_id: emit({"event": "launch", "id": eid}))
                menu.append(mi)
        else:
            empty = Gtk3.MenuItem(label=labels.get("empty", "-"))
            empty.set_sensitive(False)
            menu.append(empty)

        menu.append(Gtk3.SeparatorMenuItem())
        show_item = Gtk3.MenuItem(label=labels.get("open_mgr", "Open"))
        show_item.connect("activate", lambda _w: emit({"event": "show"}))
        menu.append(show_item)

        quit_item = Gtk3.MenuItem(label=labels.get("quit", "Quit"))
        quit_item.connect("activate", lambda _w: emit({"event": "quit"}))
        menu.append(quit_item)
        menu.show_all()
        if backend[0] == "appindicator":
            indicator.set_menu(menu)
        else:
            xapp_icon.set_secondary_menu(menu)
        return False

    def set_active(active):
        if backend[0] == "appindicator":
            IndicatorMod = backend[1]
            indicator.set_status(
                IndicatorMod.IndicatorStatus.ACTIVE if active else IndicatorMod.IndicatorStatus.PASSIVE
            )
        else:
            xapp_icon.set_visible(bool(active))
        return False

    def handle_msg(msg):
        op = msg.get("op")
        if op == "status":
            set_active(bool(msg.get("active")))
        elif op == "menu":
            build_menu(msg.get("labels") or {}, msg.get("items") or [])
        elif op == "quit":
            Gtk3.main_quit()
        return False

    def stdin_reader():
        try:
            for raw in sys.stdin:
                line = raw.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                    GLib3.idle_add(handle_msg, msg)
                except Exception:
                    continue
        finally:
            GLib3.idle_add(Gtk3.main_quit)

    build_menu({}, [])
    threading.Thread(target=stdin_reader, daemon=True).start()
    emit({"event": "ready"})
    Gtk3.main()
    return 0


def _handle_pre_gui_cli(argv):
    if "--version" in argv or "-v" in argv:
        print(VERSION)
        return 0
    if "--help" in argv or "-h" in argv:
        print(
            f"GNOME Startup Applications Manager ({VERSION})\n\n"
            "Usage: baslangic-yoneticisi [OPTIONS]\n\n"
            "Options:\n"
            "  --tray               Start minimized in the system tray\n"
            "  --unwrap-autostart   Restore GSAM-wrapped .desktop entries to standalone commands\n"
            "  -v, --version        Print version and exit\n"
            "  -h, --help           Show this help message and exit"
        )
        return 0
    if "--unwrap-autostart" in argv:
        unwrap_gsam_autostart_entries()
        return 0
    if "--tray-helper" in argv:
        return _run_tray_helper_process()
    return None


if __name__ == "__main__":
    _cli_rc = _handle_pre_gui_cli(sys.argv[1:])
    if _cli_rc is not None:
        sys.exit(_cli_rc)


# ---------------------------------------------------------------------------
# Pure-Python Runtime Scripts & Domain Helpers (Testable without GTK display)
# ---------------------------------------------------------------------------

MINIMIZE_WRAPPER_SH_SOURCE = """#!/bin/bash
TITLE="$1"
shift
if [ "${XDG_SESSION_TYPE:-}" != "wayland" ] && [ -z "${WAYLAND_DISPLAY:-}" ] && [ -n "${DISPLAY:-}" ] && command -v xdotool >/dev/null 2>&1; then
    (
        for _ in $(seq 1 30); do
            WID=$(xdotool search --name "$TITLE" 2>/dev/null | head -1)
            if [ -n "$WID" ]; then
                xdotool windowminimize "$WID" 2>/dev/null || true
                if ! command -v xprop >/dev/null 2>&1 || xprop -id "$WID" 2>/dev/null | grep -q _NET_WM_STATE_HIDDEN; then
                    break
                fi
            fi
            sleep 0.1
        done
    ) </dev/null >/dev/null 2>&1 &
fi
exec "$@"
"""

RUNNER_PY_SOURCE = """#!/usr/bin/env python3
import datetime, os, signal, subprocess, sys, time

pid_file = sys.argv[1]
cmd = sys.argv[2]
log_file = sys.argv[3]
is_terminal = len(sys.argv) > 4 and sys.argv[4] == '1'

my_pid = str(os.getpid())
os.makedirs(os.path.dirname(os.path.abspath(pid_file)), exist_ok=True)
os.makedirs(os.path.dirname(os.path.abspath(log_file)), exist_ok=True)

with open(pid_file, 'w', encoding='utf-8') as f:
    f.write(my_pid)

try:
    if os.path.exists(log_file) and os.path.getsize(log_file) > 1024 * 1024:
        with open(log_file, 'rb') as rf:
            rf.seek(-256 * 1024, os.SEEK_END)
            tail = rf.read()
        with open(log_file, 'wb') as wf:
            wf.write(tail)
except OSError:
    pass

ts_start = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
lf = open(log_file, 'a', encoding='utf-8', buffering=1)
lf.write(f"\\n=== [{ts_start}] START: {cmd} ===\\n")
lf.flush()

proc = subprocess.Popen(
    cmd, shell=True, start_new_session=True,
    stdout=(None if is_terminal else lf),
    stderr=(None if is_terminal else subprocess.STDOUT),
)

stop_signal = None
kill_deadline = None

def cleanup_pid():
    try:
        if os.path.exists(pid_file):
            with open(pid_file, 'r', encoding='utf-8') as pf:
                if pf.read().strip() == my_pid:
                    os.remove(pid_file)
    except OSError:
        pass

def handle_stop(signum, frame):
    global stop_signal, kill_deadline
    if stop_signal is None:
        stop_signal = signum
        kill_deadline = time.monotonic() + 1.5
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass

signal.signal(signal.SIGTERM, handle_stop)
signal.signal(signal.SIGINT, handle_stop)
signal.signal(signal.SIGHUP, handle_stop)

rc = 0
try:
    while True:
        try:
            rc = proc.wait(timeout=0.2)
            break
        except subprocess.TimeoutExpired:
            if kill_deadline is not None and time.monotonic() >= kill_deadline:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                rc = proc.wait()
                break
    ts_end = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    if stop_signal is not None:
        lf.write(f"=== [{ts_end}] STOPPED (signal {stop_signal}, exit {rc}) ===\\n")
    else:
        lf.write(f"=== [{ts_end}] EXIT ({rc}) ===\\n")
finally:
    try:
        lf.close()
    except Exception:
        pass
    cleanup_pid()
sys.exit(0 if stop_signal is not None else rc)
"""

_INTERPRETER_NAMES = frozenset({"bash", "sh", "zsh", "dash", "python", "python3", "perl", "ruby", "node"})
_NON_MATCHABLE_BINS = frozenset({"bash", "sh", "zsh", "dash", "env", "true", "false", "sleep"})
_VALID_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def detect_terminal_emulator():
    """Return the best installed terminal emulator binary on X11 or Wayland."""
    for candidate in ("gnome-terminal", "ptyxis", "kgx", "x-terminal-emulator", "xfce4-terminal", "konsole", "kitty", "alacritty", "xterm"):
        if shutil.which(candidate):
            return candidate
    return "gnome-terminal"


def parse_ps_table(ps_output):
    """Parse `ps -eo pid,ppid,%cpu,rss,args=` into (procs_by_pid, children_by_ppid)."""
    procs_by_pid = {}
    children_by_ppid = {}
    for line in (ps_output or "").splitlines():
        parts = line.strip().split(maxsplit=4)
        if len(parts) < 5:
            continue
        pid, ppid, cpu_s, rss_s, args = parts[0], parts[1], parts[2], parts[3], parts[4]
        if not pid.isdigit():
            continue
        try:
            cpu = float(cpu_s)
        except ValueError:
            cpu = 0.0
        try:
            rss = float(rss_s)
        except ValueError:
            rss = 0.0
        procs_by_pid[pid] = {"ppid": ppid, "cpu": cpu, "rss": rss, "args": args}
        children_by_ppid.setdefault(ppid, []).append(pid)
    return procs_by_pid, children_by_ppid


def compute_tree_usage(root_pid, procs_by_pid, children_by_ppid):
    """Recursively sum CPU% and RSS across root_pid and all descendant processes."""
    total_cpu = 0.0
    total_rss_kb = 0.0
    visited = set()
    queue = [str(root_pid)]
    while queue:
        cur = queue.pop(0)
        if cur in visited:
            continue
        visited.add(cur)
        info = procs_by_pid.get(cur)
        if info:
            total_cpu += info.get("cpu", 0.0)
            total_rss_kb += info.get("rss", 0.0)
        for child in children_by_ppid.get(cur, ()):
            if child not in visited:
                queue.append(child)

    if total_cpu > 0 or total_rss_kb > 0:
        mb = total_rss_kb / 1024.0
        if mb >= 1024.0:
            return f"[{root_pid}] {mb / 1024.0:.1f}GB | %{total_cpu:.1f}"
        return f"[{root_pid}] {mb:.0f}MB | %{total_cpu:.1f}"
    return f"[{root_pid}]"


def _strip_env_tokens(tokens):
    idx = 0
    if idx < len(tokens) and os.path.basename(tokens[idx]) == "env":
        idx += 1
        while idx < len(tokens) and (tokens[idx].startswith("-") or "=" in tokens[idx]):
            idx += 1
    else:
        while idx < len(tokens) and "=" in tokens[idx] and not tokens[idx].startswith("-"):
            idx += 1
    return tokens[idx:]


def extract_target_executable(cmd):
    """Return (executable_token, script_arg_or_None) for accurate process matching."""
    if not cmd:
        return "", None
    try:
        raw_tokens = shlex.split(cmd.strip())
    except ValueError:
        raw_tokens = cmd.strip().split()
    tokens = [t.replace("%%", "%") for t in raw_tokens if not re.fullmatch(r"%[a-zA-Z]", t)]
    tokens = _strip_env_tokens(tokens)
    if not tokens:
        return "", None

    first_base = os.path.basename(tokens[0])
    if first_base in ("gnome-terminal", "ptyxis", "kgx") and "--" in tokens:
        sep = tokens.index("--")
        tokens = _strip_env_tokens(tokens[sep + 1:])
    elif first_base in ("x-terminal-emulator", "xfce4-terminal", "konsole", "kitty", "alacritty", "xterm") and "-e" in tokens:
        sep = tokens.index("-e")
        rest = tokens[sep + 1:]
        if len(rest) == 1:
            try:
                tokens = _strip_env_tokens(shlex.split(rest[0]))
            except ValueError:
                tokens = rest[0].split()
        else:
            tokens = _strip_env_tokens(rest)

    if not tokens:
        return "", None

    exe = tokens[0]
    exe_base = os.path.basename(exe)
    if "runner.py" in exe_base:
        return "", None

    if exe_base in _INTERPRETER_NAMES:
        for arg in tokens[1:]:
            if arg in ("-c", "-m"):
                return "", None
            if not arg.startswith("-"):
                return exe, arg
        return "", None

    if exe_base in _NON_MATCHABLE_BINS:
        return "", None
    return exe, None


def find_running_app_pid(filename, cmd, procs_by_pid, scripts_dir=None, self_pid=None):
    """Locate the running PID for an autostart entry via PID file first, then exact argv match."""
    scripts_dir = scripts_dir or CUSTOM_SCRIPTS_DIR
    if self_pid is None:
        self_pid = str(os.getpid())

    if filename:
        pid_file = os.path.join(scripts_dir, "pids", f"{filename}.pid")
        if os.path.exists(pid_file):
            try:
                with open(pid_file, "r", encoding="utf-8") as f:
                    pid = f.read().strip()
                if pid in procs_by_pid:
                    args = procs_by_pid[pid]["args"]
                    if "runner.py" in args and filename in args:
                        return pid
            except OSError:
                pass

    exe, script_arg = extract_target_executable(cmd)
    if not exe:
        return None
    exe_base = os.path.basename(exe)

    for pid, info in procs_by_pid.items():
        if pid == self_pid:
            continue
        raw_args = info.get("args", "")
        if not raw_args or "runner.py" in raw_args:
            continue
        try:
            ptokens = shlex.split(raw_args)
        except ValueError:
            ptokens = raw_args.split()
        ptokens = _strip_env_tokens(ptokens)
        if not ptokens:
            continue

        p_exe = ptokens[0]
        p_base = os.path.basename(p_exe)

        if script_arg is not None:
            if p_base != exe_base and not (exe_base.startswith("python") and p_base.startswith("python")):
                continue
            if script_arg in ptokens[1:]:
                return pid
            if "/" in script_arg and any(os.path.abspath(t) == os.path.abspath(script_arg) for t in ptokens[1:] if "/" in t):
                return pid
        else:
            if "/" in exe:
                if p_exe == exe or p_base == exe_base:
                    return pid
            else:
                if p_base == exe_base:
                    return pid
    return None


def stop_app_process(filename, cmd, procs_by_pid=None, scripts_dir=None, pid_file_override=None):
    """Safely stop a running startup item: verified PID file first, exact-match SIGTERM fallback."""
    scripts_dir = scripts_dir or CUSTOM_SCRIPTS_DIR
    pid_file = pid_file_override or os.path.join(scripts_dir, "pids", f"{filename}.pid")

    if procs_by_pid is None:
        try:
            res = subprocess.run(["ps", "-eo", "pid,ppid,%cpu,rss,args="], stdout=subprocess.PIPE, text=True, timeout=3)
            procs_by_pid, _ = parse_ps_table(res.stdout)
        except Exception:
            procs_by_pid = {}

    if os.path.exists(pid_file):
        try:
            with open(pid_file, "r", encoding="utf-8") as f:
                pid_str = f.read().strip()
            if pid_str.isdigit() and pid_str in procs_by_pid:
                p_args = procs_by_pid[pid_str].get("args", "")
                pid_base = os.path.basename(pid_file)
                if "runner.py" in p_args and (pid_base in p_args or (filename and filename in p_args)):
                    os.kill(int(pid_str), signal.SIGTERM)
                    return True
            # Stale or recycled PID file — remove it instead of killing an unrelated process
            try:
                os.remove(pid_file)
            except OSError:
                pass
        except ProcessLookupError:
            try:
                os.remove(pid_file)
            except OSError:
                pass
        except OSError:
            pass

    matched_pid = find_running_app_pid(filename, cmd, procs_by_pid, scripts_dir=scripts_dir)
    if matched_pid and matched_pid.isdigit():
        try:
            os.kill(int(matched_pid), signal.SIGTERM)
            return True
        except OSError:
            return False
    return False


def escape_systemd_specifiers(text):
    """Escape % as %% so systemd unit files do not expand date/printf specifiers."""
    return (text or "").replace("%", "%%")


def unescape_systemd_specifiers(text):
    """Reverse escape_systemd_specifiers()."""
    return (text or "").replace("%%", "%")


def validate_calendar_spec(spec):
    """Validate a systemd OnCalendar= specification via systemd-analyze when present."""
    cleaned = (spec or "").strip()
    if not cleaned:
        return False, "Empty calendar specification"
    if shutil.which("systemd-analyze"):
        try:
            res = subprocess.run(
                ["systemd-analyze", "calendar", cleaned],
                capture_output=True, text=True, timeout=3,
            )
            if res.returncode != 0:
                msg = (res.stderr or res.stdout or "Invalid OnCalendar specification").strip()
                return False, msg
            return True, ""
        except Exception as e:
            return False, str(e)
    return True, ""


def parse_calendar_spec_for_ui(spec):
    """Classify an OnCalendar= expression into everyday, weekdays, date, or advanced."""
    cleaned = (spec or "").strip()
    if not cleaned:
        return {"mode": "everyday", "hour": 9, "minute": 0, "days": [], "date": None, "raw": ""}

    parts = cleaned.split()
    time_re = re.compile(r"^(\d{1,2}):(\d{2})(?::00)?$")

    if len(parts) == 2:
        date_part, time_part = parts
        tm = time_re.match(time_part)
        if tm:
            h, m = int(tm.group(1)), int(tm.group(2))
            if 0 <= h <= 23 and 0 <= m <= 59:
                if date_part == "*-*-*":
                    return {"mode": "everyday", "hour": h, "minute": m, "days": [], "date": None, "raw": cleaned}
                dm = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", date_part)
                if dm:
                    y, mo, d = int(dm.group(1)), int(dm.group(2)), int(dm.group(3))
                    if 1 <= mo <= 12 and 1 <= d <= 31:
                        return {"mode": "date", "hour": h, "minute": m, "days": [], "date": (y, mo, d), "raw": cleaned}

    if len(parts) == 3:
        days_part, date_part, time_part = parts
        tm = time_re.match(time_part)
        if date_part == "*-*-*" and tm:
            h, m = int(tm.group(1)), int(tm.group(2))
            day_tokens = [d.strip() for d in days_part.split(",") if d.strip()]
            if day_tokens and all(d in _VALID_WEEKDAYS for d in day_tokens) and 0 <= h <= 23 and 0 <= m <= 59:
                return {"mode": "weekdays", "hour": h, "minute": m, "days": day_tokens, "date": None, "raw": cleaned}

    return {"mode": "advanced", "hour": 9, "minute": 0, "days": [], "date": None, "raw": cleaned}


def parse_systemctl_show_timers(output):
    """Parse batched `systemctl --user show` output for gsam-*.timer units."""
    result = {}
    current = {}

    def flush(block):
        unit_id = block.get("Id", "").strip()
        if not unit_id:
            return
        active = block.get("ActiveState", "").strip() == "active"
        next_rt = block.get("NextElapseUSecRealtime", "").strip()
        next_mono = block.get("NextElapseUSecMonotonic", "").strip()
        next_run = "-"
        for candidate in (next_rt, next_mono):
            if candidate and candidate.lower() not in ("n/a", "0", "infinity", "-"):
                tokens = candidate.split()
                if len(tokens) >= 4 and re.match(r"^\d{4}-\d{2}-\d{2}$", tokens[1]):
                    next_run = f"{tokens[0]} {tokens[1]} {tokens[2]}"
                else:
                    next_run = candidate
                break
        result[unit_id] = {"enabled": active, "next_run": next_run}

    for raw_line in (output or "").splitlines():
        line = raw_line.strip()
        if not line:
            flush(current)
            current = {}
            continue
        if "=" in line:
            k, v = line.split("=", 1)
            if k == "Id" and current.get("Id"):
                flush(current)
                current = {}
            current[k] = v
    flush(current)
    return result


def generate_unique_desktop_filename(name, autostart_dir=None, sys_autostart_dir=None):
    """Create a collision-free, Unicode-safe .desktop filename for a new startup item."""
    autostart_dir = autostart_dir or AUTOSTART_DIR
    sys_autostart_dir = sys_autostart_dir or SYS_AUTOSTART_DIR

    slug = re.sub(r"[^\w\-]+", "-", (name or "").strip().lower(), flags=re.UNICODE).strip("-_.")
    if not slug or slug.startswith("gsam-"):
        slug = "startup-item"

    candidate = f"{slug}.desktop"
    idx = 2
    while (
        (autostart_dir and os.path.exists(os.path.join(autostart_dir, candidate)))
        or (sys_autostart_dir and os.path.exists(os.path.join(sys_autostart_dir, candidate)))
    ):
        candidate = f"{slug}-{idx}.desktop"
        idx += 1
    return candidate


def cleanup_entry_artifacts(identifier, cmd="", scripts_dir=None):
    """Delete orphan .pid, .log, and GSAM-owned inline .sh files when an item is removed."""
    scripts_dir = os.path.abspath(scripts_dir or CUSTOM_SCRIPTS_DIR)
    stem = identifier[:-8] if identifier.endswith(".desktop") else identifier

    candidates = [
        os.path.join(scripts_dir, "pids", f"{identifier}.pid"),
        os.path.join(scripts_dir, "pids", f"{stem}.pid"),
        os.path.join(scripts_dir, "logs", f"{identifier}.log"),
        os.path.join(scripts_dir, "logs", f"{stem}.log"),
        os.path.join(scripts_dir, f"{stem}.sh"),
    ]
    if cmd:
        clean_cmd = cmd.strip().strip('"').strip("'")
        abs_cmd = os.path.abspath(clean_cmd)
        if (
            abs_cmd.startswith(scripts_dir + os.sep)
            and os.path.basename(abs_cmd) not in ("runner.py", "minimize_wrapper.sh")
        ):
            candidates.append(abs_cmd)

    for p in candidates:
        try:
            if os.path.isfile(p):
                os.remove(p)
        except OSError:
            pass


def read_log_entries(identifier, is_sched=False, scripts_dir=None, max_bytes=65536):
    """Read tail of per-item runner log file plus systemd user journal for scheduled tasks."""
    scripts_dir = scripts_dir or CUSTOM_SCRIPTS_DIR
    chunks = []
    if identifier:
        log_path = os.path.join(scripts_dir, "logs", f"{identifier}.log")
        if os.path.isfile(log_path):
            try:
                size = os.path.getsize(log_path)
                with open(log_path, "rb") as f:
                    if size > max_bytes:
                        f.seek(-max_bytes, os.SEEK_END)
                    txt = f.read().decode("utf-8", errors="replace").strip()
                if txt:
                    chunks.append(txt)
            except OSError:
                pass

        if is_sched and shutil.which("journalctl"):
            try:
                res = subprocess.run(
                    ["journalctl", "--user", "-u", f"{identifier}.service", "-n", "40", "--no-pager"],
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=2,
                )
                jtxt = (res.stdout or "").strip()
                if jtxt and "-- No entries --" not in jtxt:
                    chunks.append(f"--- systemd journal ({identifier}.service) ---\n{jtxt}")
            except Exception:
                pass

    return "\n\n".join(chunks)


def clear_log_file(identifier, scripts_dir=None):
    """Truncate or remove the runner log file for an item."""
    scripts_dir = scripts_dir or CUSTOM_SCRIPTS_DIR
    if not identifier:
        return
    log_path = os.path.join(scripts_dir, "logs", f"{identifier}.log")
    try:
        if os.path.exists(log_path):
            os.remove(log_path)
    except OSError:
        pass


def is_tray_autostart_enabled(autostart_dir=None):
    autostart_dir = autostart_dir or AUTOSTART_DIR
    path = os.path.join(autostart_dir, TRAY_AUTOSTART_FILENAME)
    if not os.path.isfile(path):
        return False
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            txt = f.read()
        return "Hidden=true" not in txt and "X-GNOME-Autostart-enabled=false" not in txt
    except OSError:
        return False


def set_tray_autostart_enabled(enabled, autostart_dir=None, exec_cmd=None):
    autostart_dir = autostart_dir or AUTOSTART_DIR
    os.makedirs(autostart_dir, exist_ok=True)
    path = os.path.join(autostart_dir, TRAY_AUTOSTART_FILENAME)
    if not enabled:
        try:
            if os.path.exists(path):
                os.remove(path)
        except OSError:
            pass
        return

    if not exec_cmd:
        installed_bin = os.path.expanduser("~/.local/bin/baslangic-yoneticisi")
        if os.path.isfile(installed_bin):
            exec_cmd = f"{shlex.quote(installed_bin)} --tray"
        else:
            exec_cmd = f"python3 {shlex.quote(os.path.abspath(__file__))} --tray"

    content = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Startup Applications Manager (Tray)\n"
        f"Exec={exec_cmd}\n"
        f"Icon={APP_ICON}\n"
        "Terminal=false\n"
        "Hidden=false\n"
        "X-GNOME-Autostart-enabled=true\n"
    )
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)


def matches_app_search(query, name, cmd="", comment=""):
    q = (query or "").strip().lower()
    if not q:
        return True
    haystack = f"{name or ''}\n{cmd or ''}\n{comment or ''}".lower()
    return q in haystack


class AutostartApp:
    def __init__(self, filename, name, cmd, comment, hidden, is_sys, path, icon, terminal, delay, term_size="normal", extra_keys=None):
        self.filename = filename
        self.name = name
        self.cmd = cmd
        self.comment = comment
        self.hidden = hidden
        self.is_sys = is_sys
        self.path = path
        self.icon = icon or "application-x-executable"
        self.terminal = terminal
        self.delay = delay
        self.enabled = not hidden
        self.term_size = term_size
        self.extra_keys = dict(extra_keys) if extra_keys else {}


def is_cinnamon_dark_theme(desktop_env, gtk_theme_name):
    """Return True when running on Cinnamon with a Dark Mint/GTK theme selected."""
    de = (desktop_env or "").lower()
    theme = (gtk_theme_name or "").lower()
    return ("cinnamon" in de) and ("dark" in theme)


def _has_tray_typelib(repo):
    """Check GIRepository for AyatanaAppIndicator3, AppIndicator3, or Mint's XApp."""
    if not hasattr(repo, "enumerate_versions"):
        return False
    for ns in ("AyatanaAppIndicator3", "AppIndicator3", "XApp"):
        try:
            if repo.enumerate_versions(ns):
                return True
        except Exception:
            continue
    return False


# ---------------------------------------------------------------------------
# GTK 4 (+ Optional Libadwaita Adw 1) UI Layer with GTK 3 Missing-Pkg Dialog
# ---------------------------------------------------------------------------

def _show_missing_gtk4_bootstrap_dialog():
    """If launched on a desktop (e.g. fresh Linux Mint Cinnamon) before gir1.2-gtk-4.0
    is installed, offer one-click Polkit installation instead of crashing silently."""
    sys.stderr.write(
        "Missing GTK 4 Python bindings (gir1.2-gtk-4.0 / gir1.2-adw-1).\n"
        "Install with: sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1\n"
    )
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return 1
    try:
        import gi as _gi
        _gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk as Gtk3

        install_cmd = None
        if shutil.which("apt-get") and shutil.which("pkexec"):
            install_cmd = ["pkexec", "apt-get", "install", "-y", "python3-gi", "gir1.2-gtk-4.0", "gir1.2-adw-1", "gir1.2-ayatanaappindicator3-0.1"]
        elif shutil.which("dnf") and shutil.which("pkexec"):
            install_cmd = ["pkexec", "dnf", "install", "-y", "python3-gobject", "gtk4", "libadwaita"]
        elif shutil.which("pacman") and shutil.which("pkexec"):
            install_cmd = ["pkexec", "pacman", "-S", "--noconfirm", "python-gobject", "gtk4", "libadwaita"]

        dlg = Gtk3.MessageDialog(
            flags=0,
            message_type=Gtk3.MessageType.INFO if install_cmd else Gtk3.MessageType.ERROR,
            buttons=Gtk3.ButtonsType.OK_CANCEL if install_cmd else Gtk3.ButtonsType.OK,
            text=_("Başlangıç Uygulamaları Yöneticisi"),
        )
        dlg.format_secondary_text(
            _("Eksik sistem kütüphaneleri algılandı (gir1.2-gtk-4.0, gir1.2-adw-1).\nŞimdi otomatik kurmak için Tamam'a tıklayın.")
            + "\n\nsudo apt install gir1.2-gtk-4.0 gir1.2-adw-1"
        )
        resp = dlg.run()
        dlg.destroy()
        if install_cmd and resp == Gtk3.ResponseType.OK:
            rc = subprocess.run(install_cmd).returncode
            if rc == 0:
                os.execv(sys.executable, [sys.executable, *sys.argv])
    except Exception:
        pass
    return 1


import gi
try:
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gdk, Gio, GLib, Gtk, Pango
except (ValueError, ImportError):
    if __name__ == "__main__":
        sys.exit(_show_missing_gtk4_bootstrap_dialog())
    raise

ADW_AVAILABLE = False
Adw = None
if os.environ.get("GSAM_FORCE_NO_ADW") != "1":
    try:
        gi.require_version("Adw", "1")
        from gi.repository import Adw as _Adw
        if hasattr(_Adw, "Application") and hasattr(_Adw, "ApplicationWindow"):
            Adw = _Adw
            ADW_AVAILABLE = True
    except (ValueError, ImportError):
        ADW_AVAILABLE = False
        Adw = None

_BaseApplication = Adw.Application if ADW_AVAILABLE else Gtk.Application
_BaseAppWindow = Adw.ApplicationWindow if ADW_AVAILABLE else Gtk.ApplicationWindow


class _CompatActionRow(Gtk.ListBoxRow):
    """Pure-GTK4 drop-in replacement for Adw.ActionRow when gir1.2-adw-1 is absent."""

    def __init__(self, title="", subtitle=""):
        super().__init__()
        self.set_activatable(False)
        self._act_widget = None
        hbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        hbox.set_margin_top(10)
        hbox.set_margin_bottom(10)
        hbox.set_margin_start(12)
        hbox.set_margin_end(12)

        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        vbox.set_hexpand(True)
        vbox.set_valign(Gtk.Align.CENTER)
        self._lbl_title = Gtk.Label(label=title, xalign=0, wrap=True)
        self._lbl_title.add_css_class("heading")
        vbox.append(self._lbl_title)
        self._lbl_sub = Gtk.Label(label=subtitle, xalign=0, wrap=True)
        self._lbl_sub.add_css_class("dim-label")
        self._lbl_sub.add_css_class("caption")
        self._lbl_sub.set_visible(bool(subtitle))
        vbox.append(self._lbl_sub)
        hbox.append(vbox)

        self._suffix_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._suffix_box.set_valign(Gtk.Align.CENTER)
        hbox.append(self._suffix_box)
        self.set_child(hbox)

    def add_suffix(self, widget):
        self._suffix_box.append(widget)

    def set_activatable_widget(self, widget):
        self._act_widget = widget


class _CompatPreferencesGroup(Gtk.Box):
    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self._lbl = Gtk.Label(xalign=0)
        self._lbl.add_css_class("gsam-section-header")
        self._lbl.set_visible(False)
        self.append(self._lbl)
        self._lb = Gtk.ListBox()
        self._lb.set_selection_mode(Gtk.SelectionMode.NONE)
        self._lb.add_css_class("boxed-list")
        self.append(self._lb)

    def set_title(self, title):
        self._lbl.set_text(title or "")
        self._lbl.set_visible(bool(title))

    def add(self, row):
        self._lb.append(row)


class _CompatPreferencesPage(Gtk.ScrolledWindow):
    def __init__(self):
        super().__init__()
        self.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.set_vexpand(True)
        self._box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        self._box.set_margin_top(20)
        self._box.set_margin_bottom(20)
        self._box.set_margin_start(24)
        self._box.set_margin_end(24)
        self.set_child(self._box)

    def add(self, group):
        self._box.append(group)


class _CompatToastOverlay(Gtk.Overlay):
    def __init__(self):
        super().__init__()
        self._rev = Gtk.Revealer()
        self._rev.set_valign(Gtk.Align.END)
        self._rev.set_halign(Gtk.Align.CENTER)
        self._rev.set_margin_bottom(18)
        self._lbl = Gtk.Label()
        self._lbl.add_css_class("gsam-pill")
        self._rev.set_child(self._lbl)
        self.add_overlay(self._rev)
        self._hide_id = None

    def show_message(self, message):
        self._lbl.set_text(message)
        self._rev.set_reveal_child(True)
        if self._hide_id:
            GLib.source_remove(self._hide_id)

        def _hide():
            self._rev.set_reveal_child(False)
            self._hide_id = None
            return False

        self._hide_id = GLib.timeout_add(2500, _hide)


def _make_prefs_page():
    return Adw.PreferencesPage() if ADW_AVAILABLE else _CompatPreferencesPage()


def _make_prefs_group(title=""):
    grp = Adw.PreferencesGroup() if ADW_AVAILABLE else _CompatPreferencesGroup()
    if title:
        grp.set_title(title)
    return grp


def _make_action_row(title="", subtitle=""):
    if ADW_AVAILABLE:
        row = Adw.ActionRow()
        row.set_title(title)
        if subtitle:
            row.set_subtitle(subtitle)
        return row
    return _CompatActionRow(title=title, subtitle=subtitle)


def _make_icon_label_button(icon_name, label_text):
    btn = Gtk.Button()
    box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
    box.append(Gtk.Image.new_from_icon_name(icon_name))
    box.append(Gtk.Label(label=label_text))
    btn.set_child(box)
    return btn


def _sync_desktop_color_scheme():
    """Synchronize dark/light mode on Linux Mint Cinnamon (Mint-Y-Dark, etc.)
    where the GNOME 42 color-scheme portal may not be populated."""
    try:
        desktop = os.environ.get("XDG_CURRENT_DESKTOP", "")
        theme_name = ""
        schema_src = Gio.SettingsSchemaSource.get_default()
        if schema_src is not None and "cinnamon" in desktop.lower():
            schema = schema_src.lookup("org.cinnamon.desktop.interface", True)
            if schema is not None:
                theme_name = Gio.Settings.new("org.cinnamon.desktop.interface").get_string("gtk-theme")
        if not theme_name:
            gtk_settings = Gtk.Settings.get_default()
            if gtk_settings is not None:
                theme_name = gtk_settings.get_property("gtk-theme-name") or ""

        if is_cinnamon_dark_theme(desktop, theme_name):
            if ADW_AVAILABLE and hasattr(Adw, "StyleManager"):
                Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.PREFER_DARK)
            else:
                gtk_settings = Gtk.Settings.get_default()
                if gtk_settings is not None:
                    gtk_settings.set_property("gtk-application-prefer-dark-theme", True)
    except Exception:
        pass


def is_appindicator_available():
    """Check whether AyatanaAppIndicator3, AppIndicator3, or Linux Mint XApp
    typelib exists without loading libgtk-3 into the GTK 4 process."""
    for gir_ver in ("2.0", "3.0"):
        try:
            gi.require_version("GIRepository", gir_ver)
            from gi.repository import GIRepository
            repo_cls = GIRepository.Repository
            repo = repo_cls.dup_default() if hasattr(repo_cls, "dup_default") else repo_cls.get_default()
            return _has_tray_typelib(repo)
        except Exception:
            continue
    return False


_APP_CSS = """
.gsam-pill {
    padding: 2px 8px;
    border-radius: 999px;
    font-size: 0.82em;
    font-weight: 600;
    background-color: alpha(currentColor, 0.08);
}
.gsam-pill-running {
    padding: 2px 8px;
    border-radius: 999px;
    font-size: 0.82em;
    font-weight: 600;
    background-color: alpha(#2ec27e, 0.18);
    color: #26a269;
}
.gsam-pill-stopped {
    padding: 2px 8px;
    border-radius: 999px;
    font-size: 0.82em;
    opacity: 0.72;
    background-color: alpha(currentColor, 0.07);
}
.gsam-cmd-sub {
    font-family: monospace;
    font-size: 0.85em;
    opacity: 0.68;
}
.gsam-section-header {
    font-weight: 700;
    font-size: 1.05em;
}
.gsam-log-view {
    font-family: monospace;
    font-size: 0.92em;
    padding: 8px;
}
"""

_css_installed = False


def _ensure_css():
    global _css_installed
    if _css_installed:
        return
    display = Gdk.Display.get_default()
    if display is None:
        return
    provider = Gtk.CssProvider()
    if hasattr(provider, "load_from_string"):
        provider.load_from_string(_APP_CSS)
    else:
        try:
            provider.load_from_data(_APP_CSS.encode("utf-8"))
        except TypeError:
            provider.load_from_data(_APP_CSS, -1)
    Gtk.StyleContext.add_provider_for_display(
        display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )
    _css_installed = True


def _pick_file_dialog(parent, title, on_picked):
    """Open native portal file picker on GTK 4.10+, falling back to FileChooserNative on GTK 4.0-4.8."""
    if hasattr(Gtk, "FileDialog"):
        fd = Gtk.FileDialog(title=title)

        def _done(dlg, res):
            try:
                gf = dlg.open_finish(res)
            except GLib.Error:
                return
            if gf and gf.get_path():
                on_picked(gf.get_path())

        fd.open(parent, None, _done)
    else:
        native = Gtk.FileChooserNative.new(title, parent, Gtk.FileChooserAction.OPEN, _("Seç"), _("İptal"))

        def _resp(dlg, response):
            if response == Gtk.ResponseType.ACCEPT:
                gf = dlg.get_file()
                if gf and gf.get_path():
                    on_picked(gf.get_path())
            dlg.destroy()

        native.connect("response", _resp)
        native.show()


def make_app_icon_image(icon_str, pixel_size=32):
    """Build a Gtk.Image supporting reverse-DNS themed icons (org.gnome.*),
    standard icon names, and absolute/pixmap file paths on both X11 and Wayland."""
    img = Gtk.Image()
    img.set_pixel_size(pixel_size)
    raw = (icon_str or "").strip()
    if not raw:
        img.set_from_icon_name("application-x-executable")
        return img

    if os.path.isabs(raw) and os.path.isfile(raw):
        img.set_from_gicon(Gio.FileIcon.new(Gio.File.new_for_path(raw)))
        return img

    if "/" not in raw and os.path.splitext(raw)[1].lower() in (".png", ".svg", ".xpm"):
        pixmap_candidate = os.path.join("/usr/share/pixmaps", raw)
        if os.path.isfile(pixmap_candidate):
            img.set_from_gicon(Gio.FileIcon.new(Gio.File.new_for_path(pixmap_candidate)))
            return img
        raw = os.path.splitext(raw)[0]

    display = Gdk.Display.get_default()
    if display is not None:
        theme = Gtk.IconTheme.get_for_display(display)
        if theme.has_icon(raw):
            img.set_from_icon_name(raw)
            return img

    gicon = Gio.ThemedIcon.new_with_default_fallbacks(raw)
    gicon.append_name("application-x-executable")
    img.set_from_gicon(gicon)
    return img


def open_folder_native(folder_path):
    """Open directory in file manager natively across Wayland portals and X11."""
    if not folder_path or not os.path.exists(folder_path):
        return
    try:
        uri = Gio.File.new_for_path(folder_path).get_uri()
        Gio.AppInfo.launch_default_for_uri(uri, None)
    except Exception:
        subprocess.Popen(["xdg-open", folder_path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class CmdTextView(Gtk.ScrolledWindow):
    def __init__(self, min_height=76):
        super().__init__()
        self.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.set_min_content_height(min_height)
        self.set_has_frame(True)
        self.set_hexpand(True)
        self.tv = Gtk.TextView()
        self.tv.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.tv.set_monospace(True)
        self.tv.set_top_margin(6)
        self.tv.set_bottom_margin(6)
        self.tv.set_left_margin(8)
        self.tv.set_right_margin(8)
        self.set_child(self.tv)

    def get_text(self):
        buf = self.tv.get_buffer()
        return buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True).strip()

    def set_text(self, text):
        self.tv.get_buffer().set_text(text or "")


class InstalledAppRow(Gtk.ListBoxRow):
    def __init__(self, icon_name, name, comment, exec_cmd, terminal):
        super().__init__()
        self.icon_name = icon_name
        self.app_name = name
        self.comment = comment
        self.exec_cmd = exec_cmd
        self.terminal = terminal

        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        box.set_margin_top(6)
        box.set_margin_bottom(6)
        box.set_margin_start(8)
        box.set_margin_end(8)

        box.append(make_app_icon_image(icon_name, 28))

        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        vbox.set_hexpand(True)
        lbl_name = Gtk.Label(label=name, xalign=0)
        lbl_name.add_css_class("heading")
        lbl_name.set_ellipsize(Pango.EllipsizeMode.END)
        vbox.append(lbl_name)
        if comment:
            lbl_c = Gtk.Label(label=comment, xalign=0)
            lbl_c.add_css_class("dim-label")
            lbl_c.add_css_class("caption")
            lbl_c.set_ellipsize(Pango.EllipsizeMode.END)
            vbox.append(lbl_c)
        box.append(vbox)
        self.set_child(box)


class CommandSourceEditor:
    """Shared 3-tab command selector used by both AppDialog and ScheduleDialog."""

    def __init__(self, parent_window, entry_name, terminal_toggle, entry_comment=None, on_icon_picked=None):
        self.parent_window = parent_window
        self.entry_name = entry_name
        self.terminal_toggle = terminal_toggle
        self.entry_comment = entry_comment
        self.on_icon_picked = on_icon_picked

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.SLIDE_LEFT_RIGHT)

        file_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.entry_cmd = CmdTextView(min_height=80)
        file_box.append(self.entry_cmd)

        btn_browse = Gtk.Button(icon_name="folder-open-symbolic")
        btn_browse.set_valign(Gtk.Align.START)
        btn_browse.set_tooltip_text(_("Dosya Seç"))
        btn_browse.connect("clicked", self.on_browse_clicked)
        file_box.append(btn_browse)

        self.text_buffer = Gtk.TextBuffer()
        self.text_view = Gtk.TextView(buffer=self.text_buffer)
        self.text_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.text_view.set_monospace(True)
        self.text_view.set_top_margin(6)
        self.text_view.set_bottom_margin(6)
        self.text_view.set_left_margin(8)
        self.text_view.set_right_margin(8)
        scroll_tv = Gtk.ScrolledWindow()
        scroll_tv.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll_tv.set_min_content_height(120)
        scroll_tv.set_has_frame(True)
        scroll_tv.set_child(self.text_view)

        self.stack.add_titled(file_box, "file", _("Mevcut Dosya / Komut Seç"))
        self.stack.add_titled(scroll_tv, "code", _("Mini Editör (Kodu Buraya Yaz)"))
        self.stack.add_titled(self._build_installed_apps_page(), "installed", _("Kurulu Uygulamalar"))

        switcher = Gtk.StackSwitcher()
        switcher.set_stack(self.stack)
        switcher.set_halign(Gtk.Align.START)

        self.widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.widget.set_hexpand(True)
        self.widget.set_vexpand(True)
        self.widget.append(switcher)
        self.widget.append(self.stack)

    def is_code_mode(self):
        return self.stack.get_visible_child_name() == "code"

    def get_command_text(self):
        if self.is_code_mode():
            buf = self.text_buffer
            return buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True).strip()
        return self.entry_cmd.get_text().strip()

    def set_command_text(self, text):
        self.entry_cmd.set_text(text)
        self.stack.set_visible_child_name("file")

    def show_code(self, content):
        self.text_buffer.set_text(content)
        self.stack.set_visible_child_name("code")

    def _build_installed_apps_page(self):
        self.installed_search = Gtk.SearchEntry()
        self.installed_search.set_placeholder_text(_("Uygulama Ara..."))

        self.installed_listbox = Gtk.ListBox()
        self.installed_listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.installed_listbox.add_css_class("boxed-list")
        self.installed_listbox.set_filter_func(self._filter_installed_row)
        self.installed_listbox.connect("row-activated", lambda _lb, row: self._apply_installed_row(row))
        self.installed_search.connect("search-changed", lambda _w: self.installed_listbox.invalidate_filter())

        self._populate_installed_apps()

        scroll_installed = Gtk.ScrolledWindow()
        scroll_installed.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll_installed.set_min_content_height(150)
        scroll_installed.set_vexpand(True)
        scroll_installed.set_child(self.installed_listbox)

        btn_use_installed = Gtk.Button(label=_("Seçileni Kullan"))
        btn_use_installed.connect("clicked", lambda _w: self._apply_installed_row(self.installed_listbox.get_selected_row()))

        vbox_installed = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        vbox_installed.set_vexpand(True)
        vbox_installed.append(self.installed_search)
        vbox_installed.append(scroll_installed)
        vbox_installed.append(btn_use_installed)
        return vbox_installed

    def _populate_installed_apps(self):
        seen_names = set()
        entries = []
        for app_info in Gio.AppInfo.get_all():
            try:
                if not app_info.should_show():
                    continue
                name = app_info.get_display_name() or app_info.get_name()
                if not name or name in seen_names:
                    continue
                exec_cmd = self._clean_exec_command(app_info)
                if not exec_cmd:
                    continue
                seen_names.add(name)

                icon_name = "application-x-executable"
                icon_obj = app_info.get_icon()
                if isinstance(icon_obj, Gio.ThemedIcon):
                    names = icon_obj.get_names()
                    if names:
                        icon_name = names[0]
                elif isinstance(icon_obj, Gio.FileIcon) and icon_obj.get_file():
                    icon_name = icon_obj.get_file().get_path() or icon_name

                comment = app_info.get_description() or ""
                terminal = bool(app_info.get_boolean("Terminal")) if isinstance(app_info, Gio.DesktopAppInfo) else False
                entries.append((icon_name, name, comment, exec_cmd, terminal))
            except Exception:
                continue

        entries.sort(key=lambda e: e[1].lower())
        for entry in entries:
            self.installed_listbox.append(InstalledAppRow(*entry))

    def _clean_exec_command(self, app_info):
        cmdline = app_info.get_commandline()
        if not cmdline:
            return ""
        try:
            tokens = shlex.split(cmdline)
        except ValueError:
            return cmdline.strip()
        tokens = [t for t in tokens if not re.fullmatch(r"%[a-zA-Z]", t)]
        if not tokens:
            return ""
        return " ".join(shlex.quote(t) for t in tokens)

    def _filter_installed_row(self, row):
        q = self.installed_search.get_text().strip().lower()
        if not q:
            return True
        return q in row.app_name.lower() or q in (row.comment or "").lower()

    def _apply_installed_row(self, row):
        if row is None:
            return
        self.entry_name.set_text(row.app_name)
        if self.entry_comment is not None:
            self.entry_comment.set_text(row.comment)
        self.entry_cmd.set_text(row.exec_cmd)
        self.terminal_toggle.set_active(row.terminal)
        if self.on_icon_picked:
            self.on_icon_picked(row.icon_name)
        self.stack.set_visible_child_name("file")

    def on_browse_clicked(self, _widget):
        def _picked(filepath):
            self.entry_cmd.set_text(f'"{filepath}"' if " " in filepath else filepath)
            if not self.entry_name.get_text().strip():
                stem = os.path.splitext(os.path.basename(filepath))[0]
                self.entry_name.set_text(stem.replace("-", " ").replace("_", " ").title())
            if filepath.endswith((".sh", ".py")):
                self.terminal_toggle.set_active(True)

        _pick_file_dialog(self.parent_window, _("Çalıştırılacak Dosyayı Seçin"), _picked)


def present_confirm_dialog(parent, heading, body="", responses=None, on_response=None):
    """Universal GTK 4 modal confirmation/alert dialog compatible with Linux Mint 21
    (GTK 4.6 / Libadwaita 1.1), Mint 22, GNOME 42-48, and pure GTK 4 without Adw."""
    if responses is None:
        responses = [("ok", _("Tamam"), False)]

    dlg = Gtk.Window(title=heading, transient_for=parent, modal=True, resizable=False)
    dlg.set_default_size(420, -1)

    vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
    vbox.set_margin_top(22)
    vbox.set_margin_bottom(18)
    vbox.set_margin_start(22)
    vbox.set_margin_end(22)

    lbl_h = Gtk.Label(label=heading, wrap=True, xalign=0)
    lbl_h.add_css_class("title-3")
    lbl_h.set_max_width_chars(46)
    vbox.append(lbl_h)

    if body:
        lbl_b = Gtk.Label(label=body, wrap=True, xalign=0)
        lbl_b.add_css_class("dim-label")
        lbl_b.set_max_width_chars(50)
        vbox.append(lbl_b)

    btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    btn_box.set_halign(Gtk.Align.END)
    btn_box.set_margin_top(6)

    def _finish(resp_id):
        dlg.close()
        if on_response is not None:
            on_response(resp_id)

    for resp_id, label, is_destructive in responses:
        btn = Gtk.Button(label=label)
        if is_destructive:
            btn.add_css_class("destructive-action")
        elif len(responses) == 1:
            btn.add_css_class("suggested-action")
        btn.connect("clicked", lambda _b, rid=resp_id: _finish(rid))
        btn_box.append(btn)

    key_ctrl = Gtk.EventControllerKey.new()
    close_resp = responses[0][0]
    key_ctrl.connect(
        "key-pressed",
        lambda _c, kv, _kc, _st: (_finish(close_resp), True)[1] if Gdk.keyval_name(kv) == "Escape" else False,
    )
    dlg.add_controller(key_ctrl)

    vbox.append(btn_box)
    dlg.set_child(vbox)
    dlg.present()
    return dlg


def show_error_dialog(parent, heading, body):
    return present_confirm_dialog(parent, heading, body, responses=[("ok", _("Tamam"), False)])


class AppDialog(Gtk.Window):
    def __init__(self, parent, title, app=None, on_save=None):
        super().__init__(title=title, transient_for=parent, modal=True)
        self.set_default_size(640, 500)
        self.on_save_cb = on_save
        self.original_icon = app.icon if app else "application-x-executable"

        hb = Gtk.HeaderBar()
        hb.set_show_title_buttons(False)

        btn_cancel = Gtk.Button(label=_("İptal"))
        btn_cancel.connect("clicked", lambda _w: self.close())
        hb.pack_start(btn_cancel)

        btn_save = Gtk.Button(label=_("Kaydet"))
        btn_save.add_css_class("suggested-action")
        btn_save.connect("clicked", self._on_save_clicked)
        hb.pack_end(btn_save)
        self.set_titlebar(hb)

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        body.set_margin_top(18)
        body.set_margin_bottom(18)
        body.set_margin_start(20)
        body.set_margin_end(20)
        body.set_vexpand(True)

        grid = Gtk.Grid(row_spacing=12, column_spacing=14)
        body.append(grid)

        lbl_name = Gtk.Label(label=_("Uygulama Adı:"), xalign=0)
        lbl_name.add_css_class("dim-label")
        grid.attach(lbl_name, 0, 0, 1, 1)

        name_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.btn_icon_preview = Gtk.Button()
        self.btn_icon_preview.set_tooltip_text(_("İkon Seç"))
        self._refresh_icon_preview()
        self.btn_icon_preview.connect("clicked", self._on_pick_icon_clicked)
        name_row.append(self.btn_icon_preview)

        self.entry_name = Gtk.Entry(placeholder_text=_("Örn: Yedekleme"))
        self.entry_name.set_hexpand(True)
        name_row.append(self.entry_name)
        grid.attach(name_row, 1, 0, 1, 1)

        lbl_comment = Gtk.Label(label=_("Açıklama (İsteğe):"), xalign=0)
        lbl_comment.add_css_class("dim-label")
        grid.attach(lbl_comment, 0, 1, 1, 1)
        self.entry_comment = Gtk.Entry(placeholder_text=_("Kısaca açıklama yazın..."))
        self.entry_comment.set_hexpand(True)
        grid.attach(self.entry_comment, 1, 1, 1, 1)

        lbl_delay = Gtk.Label(label=_("Gecikme (Sn):"), xalign=0)
        lbl_delay.add_css_class("dim-label")
        grid.attach(lbl_delay, 0, 2, 1, 1)
        self.spin_delay = Gtk.SpinButton.new_with_range(0, 300, 1)
        self.spin_delay.set_halign(Gtk.Align.START)
        self.spin_delay.set_tooltip_text(_("Sistem açıldıktan kaç saniye sonra çalışsın?"))
        grid.attach(self.spin_delay, 1, 2, 1, 1)

        lbl_term = Gtk.Label(label=_("Pencere Modu:"), xalign=0)
        lbl_term.add_css_class("dim-label")
        grid.attach(lbl_term, 0, 3, 1, 1)

        term_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.check_terminal = Gtk.CheckButton(label=_("Terminalde çalıştır"))
        term_box.append(self.check_terminal)

        self.combo_term_size = Gtk.ComboBoxText()
        self.combo_term_size.append("maximize", _("Tam Ekran"))
        self.combo_term_size.append("normal", _("Normal"))
        self.combo_term_size.append("minimize", _("Küçültülmüş"))
        self.combo_term_size.set_active_id("normal")
        self.combo_term_size.set_sensitive(False)
        self.check_terminal.connect("toggled", lambda w: self.combo_term_size.set_sensitive(w.get_active()))
        term_box.append(self.combo_term_size)
        grid.attach(term_box, 1, 3, 1, 1)

        lbl_source = Gtk.Label(label=_("Çalışacak Dosya/Kod:"), xalign=0)
        lbl_source.add_css_class("dim-label")
        lbl_source.set_valign(Gtk.Align.START)
        grid.attach(lbl_source, 0, 4, 1, 1)

        self.cmd_source = CommandSourceEditor(
            self,
            self.entry_name,
            self.check_terminal,
            entry_comment=self.entry_comment,
            on_icon_picked=self._set_icon,
        )
        grid.attach(self.cmd_source.widget, 1, 4, 1, 1)

        self.set_child(body)

        if app:
            self.entry_name.set_text(app.name)
            self.entry_comment.set_text(app.comment)
            self.check_terminal.set_active(app.terminal)
            self.combo_term_size.set_active_id(app.term_size or "normal")
            self.combo_term_size.set_sensitive(app.terminal)
            self.spin_delay.set_value(app.delay)

            clean_cmd_path = app.cmd.strip().strip('"').strip("'")
            if clean_cmd_path.startswith(CUSTOM_SCRIPTS_DIR) and os.path.isfile(clean_cmd_path):
                try:
                    with open(clean_cmd_path, "r", encoding="utf-8") as f:
                        lines = f.readlines()
                    content = "".join(lines[1:] if lines and lines[0].startswith("#!") else lines)
                    self.cmd_source.show_code(content.strip())
                except OSError:
                    self.cmd_source.set_command_text(app.cmd)
            else:
                self.cmd_source.set_command_text(app.cmd)

    def _set_icon(self, icon_name):
        self.original_icon = icon_name or "application-x-executable"
        self._refresh_icon_preview()

    def _refresh_icon_preview(self):
        self.btn_icon_preview.set_child(make_app_icon_image(self.original_icon, 24))

    def _on_pick_icon_clicked(self, _btn):
        _pick_file_dialog(self, _("İkon Seç"), self._set_icon)

    def _on_save_clicked(self, _btn):
        name = self.entry_name.get_text().strip()
        is_code = self.cmd_source.is_code_mode()
        cmd = self.cmd_source.get_command_text()

        if not name and cmd:
            if is_code:
                name = _("Özel Kod")
            else:
                first_tok = cmd.split()[0].strip('"').strip("'")
                name = os.path.splitext(os.path.basename(first_tok))[0].title() or _("Özel Kod")
            self.entry_name.set_text(name)

        if not name or not cmd:
            show_error_dialog(self, _("Eksik Bilgi!"), _("Lütfen isim ve komut kısımlarını boş bırakmayınız."))
            return

        payload = {
            "name": name,
            "comment": self.entry_comment.get_text().strip(),
            "terminal": self.check_terminal.get_active(),
            "term_size": self.combo_term_size.get_active_id() or "normal",
            "delay": int(self.spin_delay.get_value()),
            "icon": self.original_icon,
            "is_code": is_code,
            "cmd": cmd,
        }
        if self.on_save_cb:
            self.on_save_cb(payload)
        self.close()


class ScheduleDialog(Gtk.Window):
    def __init__(self, parent, title, task=None, on_save=None):
        super().__init__(title=title, transient_for=parent, modal=True)
        self.set_default_size(680, 560)
        self.on_save_cb = on_save

        hb = Gtk.HeaderBar()
        hb.set_show_title_buttons(False)

        btn_cancel = Gtk.Button(label=_("İptal"))
        btn_cancel.connect("clicked", lambda _w: self.close())
        hb.pack_start(btn_cancel)

        btn_save = Gtk.Button(label=_("Kaydet"))
        btn_save.add_css_class("suggested-action")
        btn_save.connect("clicked", self._on_save_clicked)
        hb.pack_end(btn_save)
        self.set_titlebar(hb)

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        body.set_margin_top(18)
        body.set_margin_bottom(18)
        body.set_margin_start(20)
        body.set_margin_end(20)
        body.set_vexpand(True)

        grid = Gtk.Grid(row_spacing=12, column_spacing=14)
        body.append(grid)

        lbl_name = Gtk.Label(label=_("Görev Adı:"), xalign=0)
        lbl_name.add_css_class("dim-label")
        grid.attach(lbl_name, 0, 0, 1, 1)
        self.entry_name = Gtk.Entry(placeholder_text=_("Örn: Otomatik Yedekleme"))
        self.entry_name.set_hexpand(True)
        grid.attach(self.entry_name, 1, 0, 1, 1)

        self.switch_term = Gtk.Switch()
        self.switch_term.set_halign(Gtk.Align.START)
        self.switch_term.set_valign(Gtk.Align.CENTER)

        lbl_cmd = Gtk.Label(label=_("Komut / Dosya:"), xalign=0)
        lbl_cmd.add_css_class("dim-label")
        lbl_cmd.set_valign(Gtk.Align.START)
        grid.attach(lbl_cmd, 0, 1, 1, 1)
        self.cmd_source = CommandSourceEditor(self, self.entry_name, self.switch_term)
        grid.attach(self.cmd_source.widget, 1, 1, 1, 1)

        lbl_term = Gtk.Label(label=_("Terminalde Çalıştır:"), xalign=0)
        lbl_term.add_css_class("dim-label")
        grid.attach(lbl_term, 0, 2, 1, 1)
        grid.attach(self.switch_term, 1, 2, 1, 1)

        lbl_type = Gtk.Label(label=_("Tetikleyici:"), xalign=0)
        lbl_type.add_css_class("dim-label")
        grid.attach(lbl_type, 0, 3, 1, 1)
        self.combo_type = Gtk.ComboBoxText()
        self.combo_type.append("interval", _("Belirli Aralıklarla (Tekrarla)"))
        self.combo_type.append("calendar", _("Belirli Gün/Saat (Takvim)"))
        self.combo_type.append("boot", _("Sistem Açılışında (Boot)"))
        self.combo_type.append("login", _("Oturum Açılışında (Login)"))
        self.combo_type.set_active_id("interval")
        grid.attach(self.combo_type, 1, 3, 1, 1)

        self.stack = Gtk.Stack()

        # Interval page
        box_int = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.spin_int = Gtk.SpinButton.new_with_range(1, 1000, 1)
        self.combo_int_unit = Gtk.ComboBoxText()
        for uid, ulbl in [
            ("s", _("Saniye")), ("min", _("Dakika")), ("h", _("Saat")),
            ("d", _("Gün")), ("w", _("Hafta")), ("M", _("Ay")), ("y", _("Yıl")),
        ]:
            self.combo_int_unit.append(uid, ulbl)
        self.combo_int_unit.set_active_id("min")
        box_int.append(self.spin_int)
        box_int.append(self.combo_int_unit)
        self.stack.add_named(box_int, "interval")

        # Calendar page (Easy modes: Everyday / Weekdays / Date + Advanced expression)
        box_cal_outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        cal_top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)

        self.combo_cal_mode = Gtk.ComboBoxText()
        self.combo_cal_mode.append("everyday", _("Her Gün"))
        self.combo_cal_mode.append("weekdays", _("Haftanın Günleri"))
        self.combo_cal_mode.append("date", _("Tarih Seç"))
        self.combo_cal_mode.set_active_id("everyday")
        cal_top.append(self.combo_cal_mode)

        self.cal_date_btn = Gtk.MenuButton(label=_("Tarih Seç"))
        self.cal_date_btn.set_visible(False)
        popover = Gtk.Popover()
        self.cal_widget = Gtk.Calendar()
        popover.set_child(self.cal_widget)
        self.cal_date_btn.set_popover(popover)
        self.cal_widget.connect("day-selected", self._on_cal_day_selected)
        cal_top.append(self.cal_date_btn)

        cal_top.append(Gtk.Label(label=_("Saat:")))
        self.spin_cal_h = Gtk.SpinButton.new_with_range(0, 23, 1)
        self.spin_cal_h.set_value(9)
        self.spin_cal_m = Gtk.SpinButton.new_with_range(0, 59, 1)
        cal_top.append(self.spin_cal_h)
        cal_top.append(Gtk.Label(label=":"))
        cal_top.append(self.spin_cal_m)

        self.chk_adv = Gtk.CheckButton(label=_("Gelişmiş"))
        cal_top.append(self.chk_adv)
        box_cal_outer.append(cal_top)

        # Weekday toggle buttons row
        self.box_weekdays = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self.box_weekdays.set_visible(False)
        self.weekday_btns = {}
        day_labels = [
            ("Mon", _("Pzt")), ("Tue", _("Sal")), ("Wed", _("Çar")),
            ("Thu", _("Per")), ("Fri", _("Cum")), ("Sat", _("Cmt")), ("Sun", _("Paz")),
        ]
        for code, lbl in day_labels:
            tb = Gtk.ToggleButton(label=lbl)
            if code == "Mon":
                tb.set_active(True)
            self.weekday_btns[code] = tb
            self.box_weekdays.append(tb)
        box_cal_outer.append(self.box_weekdays)

        self.entry_cal = Gtk.Entry(placeholder_text="Mon,Wed *-*-* 09:00:00")
        self.entry_cal.set_visible(False)
        box_cal_outer.append(self.entry_cal)

        self.combo_cal_mode.connect("changed", self._update_cal_visibility)
        self.chk_adv.connect("toggled", self._on_adv_toggled)
        self.stack.add_named(box_cal_outer, "calendar")

        # Boot & Login pages
        box_boot = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        box_boot.append(Gtk.Label(label=_("Gecikme:")))
        self.spin_boot = Gtk.SpinButton.new_with_range(0, 3600, 1)
        box_boot.append(self.spin_boot)
        box_boot.append(Gtk.Label(label=_("Saniye")))
        self.stack.add_named(box_boot, "boot")

        box_login = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        box_login.append(Gtk.Label(label=_("Gecikme:")))
        self.spin_login = Gtk.SpinButton.new_with_range(0, 3600, 1)
        box_login.append(self.spin_login)
        box_login.append(Gtk.Label(label=_("Saniye")))
        self.stack.add_named(box_login, "login")

        grid.attach(self.stack, 1, 4, 1, 1)
        self.combo_type.connect("changed", lambda c: self.stack.set_visible_child_name(c.get_active_id() or "interval"))

        self.set_child(body)

        if task:
            self.entry_name.set_text(task["name"])
            self.switch_term.set_active(bool(task.get("is_terminal", False)))
            cmd_text = task["cmd"]
            clean_path = cmd_text.strip().strip('"').strip("'")
            if clean_path.startswith(CUSTOM_SCRIPTS_DIR) and os.path.isfile(clean_path):
                try:
                    with open(clean_path, "r", encoding="utf-8") as f:
                        lines = f.readlines()
                    content = "".join(lines[1:] if lines and lines[0].startswith("#!") else lines)
                    self.cmd_source.show_code(content.strip())
                except OSError:
                    self.cmd_source.set_command_text(cmd_text)
            else:
                self.cmd_source.set_command_text(cmd_text)

            t_type = task["type"] or "interval"
            self.combo_type.set_active_id(t_type)
            self.stack.set_visible_child_name(t_type)
            if t_type == "interval":
                self.spin_int.set_value(int(task.get("val_int", 1)))
                self.combo_int_unit.set_active_id(task.get("val_unit") or "min")
            elif t_type == "calendar":
                self._load_calendar_spec(task.get("val_cal", ""))
            elif t_type == "boot":
                self.spin_boot.set_value(int(task.get("val_delay", 0)))
            elif t_type == "login":
                self.spin_login.set_value(int(task.get("val_delay", 0)))

    def _load_calendar_spec(self, spec):
        parsed = parse_calendar_spec_for_ui(spec)
        mode = parsed["mode"]
        self._loading_cal = True
        try:
            self.entry_cal.set_text(parsed["raw"])
            if mode == "advanced":
                self.chk_adv.set_active(True)
                self._update_cal_visibility()
                return

            self.chk_adv.set_active(False)
            self.spin_cal_h.set_value(parsed["hour"])
            self.spin_cal_m.set_value(parsed["minute"])
            self.combo_cal_mode.set_active_id(mode)
            if mode == "weekdays":
                for code, tb in self.weekday_btns.items():
                    tb.set_active(code in parsed["days"])
            elif mode == "date" and parsed["date"]:
                y, mo, d = parsed["date"]
                dt = GLib.DateTime.new_local(y, mo, d, 0, 0, 0)
                if dt is not None:
                    self.cal_widget.select_day(dt)
                    self.cal_date_btn.set_label(f"{y:04d}-{mo:02d}-{d:02d}")
            self._update_cal_visibility()
        finally:
            self._loading_cal = False

    def _on_cal_day_selected(self, cal):
        dt = cal.get_date()
        self.cal_date_btn.set_label(f"{dt.get_year():04d}-{dt.get_month():02d}-{dt.get_day_of_month():02d}")

    def _update_cal_visibility(self, *_args):
        adv = self.chk_adv.get_active()
        mode = self.combo_cal_mode.get_active_id() or "everyday"
        self.combo_cal_mode.set_sensitive(not adv)
        self.spin_cal_h.set_sensitive(not adv)
        self.spin_cal_m.set_sensitive(not adv)
        self.cal_date_btn.set_visible((not adv) and mode == "date")
        self.box_weekdays.set_visible((not adv) and mode == "weekdays")
        self.entry_cal.set_visible(adv)
        if not adv and mode == "date":
            self._on_cal_day_selected(self.cal_widget)

    def _on_adv_toggled(self, btn):
        if getattr(self, "_loading_cal", False):
            return
        if btn.get_active():
            self.entry_cal.set_text(self._build_easy_cal_string())
            self._update_cal_visibility()
        else:
            self._load_calendar_spec(self.entry_cal.get_text())

    def _build_easy_cal_string(self):
        mode = self.combo_cal_mode.get_active_id() or "everyday"
        time_str = f"{int(self.spin_cal_h.get_value()):02d}:{int(self.spin_cal_m.get_value()):02d}:00"
        if mode == "weekdays":
            chosen = [code for code, tb in self.weekday_btns.items() if tb.get_active()]
            if not chosen:
                chosen = ["Mon"]
            return f"{','.join(chosen)} *-*-* {time_str}"
        if mode == "date":
            dt = self.cal_widget.get_date()
            return f"{dt.get_year():04d}-{dt.get_month():02d}-{dt.get_day_of_month():02d} {time_str}"
        return f"*-*-* {time_str}"

    def get_cal_string(self):
        if self.chk_adv.get_active():
            return self.entry_cal.get_text().strip()
        return self._build_easy_cal_string()

    def _on_save_clicked(self, _btn):
        name = self.entry_name.get_text().strip()
        is_code = self.cmd_source.is_code_mode()
        cmd = self.cmd_source.get_command_text()

        if not name and cmd:
            first_tok = cmd.split()[0].strip('"').strip("'")
            name = _("Özel Kod") if is_code else (os.path.splitext(os.path.basename(first_tok))[0].title() or _("Özel Kod"))
            self.entry_name.set_text(name)

        if not name or not cmd:
            show_error_dialog(self, _("Eksik Bilgi!"), _("Lütfen görev adını ve çalıştırılacak komutu boş bırakmayınız."))
            return

        t_type = self.combo_type.get_active_id() or "interval"
        v1, v2 = "", ""
        if t_type == "interval":
            v1 = str(int(self.spin_int.get_value()))
            v2 = self.combo_int_unit.get_active_id() or "min"
        elif t_type == "calendar":
            v1 = self.get_cal_string()
            ok, msg = validate_calendar_spec(v1)
            if not ok:
                show_error_dialog(self, _("Görev Başlatılamadı"), msg or _("Geçersiz zamanlayıcı ayarı."))
                return
        elif t_type == "boot":
            v1 = str(int(self.spin_boot.get_value()))
        elif t_type == "login":
            v1 = str(int(self.spin_login.get_value()))

        payload = {
            "name": name,
            "is_code": is_code,
            "cmd": cmd,
            "is_terminal": self.switch_term.get_active(),
            "type": t_type,
            "v1": v1,
            "v2": v2,
        }
        if self.on_save_cb:
            if self.on_save_cb(payload):
                self.close()


class StartupAppRow(Gtk.ListBoxRow):
    def __init__(self, app: AutostartApp, on_toggle, on_edit, on_context_menu):
        super().__init__()
        self.app_data = app
        self.is_running = False
        self.usage_text = ""

        hbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        hbox.set_margin_top(8)
        hbox.set_margin_bottom(8)
        hbox.set_margin_start(12)
        hbox.set_margin_end(12)

        self.sw_enabled = Gtk.Switch()
        self.sw_enabled.set_valign(Gtk.Align.CENTER)
        self.sw_enabled.set_active(app.enabled)
        self._sw_handler = self.sw_enabled.connect("notify::active", lambda sw, _p: on_toggle(self, sw.get_active()))
        hbox.append(self.sw_enabled)

        hbox.append(make_app_icon_image(app.icon, 32))

        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        vbox.set_hexpand(True)
        vbox.set_valign(Gtk.Align.CENTER)

        lbl_name = Gtk.Label(label=app.name, xalign=0)
        lbl_name.add_css_class("heading")
        lbl_name.set_ellipsize(Pango.EllipsizeMode.END)
        vbox.append(lbl_name)

        sub_parts = []
        if app.comment:
            sub_parts.append(app.comment)
        sub_parts.append(app.cmd)
        lbl_sub = Gtk.Label(label=" — ".join(sub_parts), xalign=0)
        lbl_sub.add_css_class("gsam-cmd-sub")
        lbl_sub.set_ellipsize(Pango.EllipsizeMode.END)
        vbox.append(lbl_sub)
        hbox.append(vbox)

        badges = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        badges.set_valign(Gtk.Align.CENTER)

        if app.delay > 0:
            lbl_delay = Gtk.Label(label=f"{app.delay} {_('sn')}")
            lbl_delay.add_css_class("gsam-pill")
            badges.append(lbl_delay)

        if app.terminal:
            if app.term_size == "maximize":
                t_lbl = _("Evet (Max)")
            elif app.term_size == "minimize":
                t_lbl = _("Evet (Min)")
            else:
                t_lbl = _("Evet (Normal)")
            lbl_term = Gtk.Label(label=f"Terminal: {t_lbl}")
            lbl_term.add_css_class("gsam-pill")
            badges.append(lbl_term)

        self.lbl_usage = Gtk.Label(label="")
        self.lbl_usage.add_css_class("gsam-pill")
        self.lbl_usage.set_visible(False)
        badges.append(self.lbl_usage)

        self.lbl_status = Gtk.Label()
        badges.append(self.lbl_status)
        self.update_runtime_state(False, "")

        hbox.append(badges)
        self.set_child(hbox)

        dbl = Gtk.GestureClick.new()
        dbl.set_button(1)
        dbl.connect("pressed", lambda _g, n_press, _x, _y: on_edit(self) if n_press == 2 else None)
        self.add_controller(dbl)

        rclick = Gtk.GestureClick.new()
        rclick.set_button(3)
        rclick.connect("pressed", lambda _g, _n, x, y: on_context_menu(self, x, y))
        self.add_controller(rclick)

    def update_runtime_state(self, running, usage):
        self.is_running = running
        self.usage_text = usage or ""
        if self.usage_text:
            self.lbl_usage.set_text(self.usage_text)
            self.lbl_usage.set_visible(True)
        else:
            self.lbl_usage.set_visible(False)

        self.lbl_status.remove_css_class("gsam-pill-running")
        self.lbl_status.remove_css_class("gsam-pill-stopped")
        if running:
            self.lbl_status.set_text(f"🟢 {_('Çalışıyor')}")
            self.lbl_status.add_css_class("gsam-pill-running")
        else:
            self.lbl_status.set_text(f"⚪ {_('Durdu')}")
            self.lbl_status.add_css_class("gsam-pill-stopped")


class ScheduledTaskRow(Gtk.ListBoxRow):
    def __init__(self, task: dict, on_toggle, on_edit, on_context_menu):
        super().__init__()
        self.task_data = task

        hbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        hbox.set_margin_top(8)
        hbox.set_margin_bottom(8)
        hbox.set_margin_start(12)
        hbox.set_margin_end(12)

        self.sw_enabled = Gtk.Switch()
        self.sw_enabled.set_valign(Gtk.Align.CENTER)
        self.sw_enabled.set_active(bool(task.get("enabled", False)))
        self.sw_enabled.connect("notify::active", lambda sw, _p: on_toggle(self, sw.get_active()))
        hbox.append(self.sw_enabled)

        hbox.append(make_app_icon_image("alarm-symbolic", 28))

        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        vbox.set_hexpand(True)
        vbox.set_valign(Gtk.Align.CENTER)
        lbl_name = Gtk.Label(label=task["name"], xalign=0)
        lbl_name.add_css_class("heading")
        lbl_name.set_ellipsize(Pango.EllipsizeMode.END)
        vbox.append(lbl_name)

        lbl_cmd = Gtk.Label(label=task["cmd"], xalign=0)
        lbl_cmd.add_css_class("gsam-cmd-sub")
        lbl_cmd.set_ellipsize(Pango.EllipsizeMode.END)
        vbox.append(lbl_cmd)
        hbox.append(vbox)

        badges = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        badges.set_valign(Gtk.Align.CENTER)

        lbl_trig = Gtk.Label(label=task["trigger_desc"])
        lbl_trig.add_css_class("gsam-pill")
        badges.append(lbl_trig)

        self.lbl_next = Gtk.Label(label=task.get("next_run", "-"))
        self.lbl_next.add_css_class("gsam-pill")
        badges.append(self.lbl_next)

        hbox.append(badges)
        self.set_child(hbox)

        dbl = Gtk.GestureClick.new()
        dbl.set_button(1)
        dbl.connect("pressed", lambda _g, n_press, _x, _y: on_edit(self) if n_press == 2 else None)
        self.add_controller(dbl)

        rclick = Gtk.GestureClick.new()
        rclick.set_button(3)
        rclick.connect("pressed", lambda _g, _n, x, y: on_context_menu(self, x, y))
        self.add_controller(rclick)

    def set_next_run(self, text):
        self.task_data["next_run"] = text
        self.lbl_next.set_text(text)


class AutostartManager(_BaseAppWindow):
    def __init__(self, application=None, start_in_tray=False):
        kwargs = {"title": _("Başlangıç Uygulamaları Yöneticisi")}
        if application is not None:
            kwargs["application"] = application
        super().__init__(**kwargs)
        _ensure_css()
        _sync_desktop_color_scheme()

        self.set_icon_name(APP_ICON)
        self.start_in_tray = start_in_tray
        self.tray_proc = None
        self.tray_available = is_appindicator_available()
        self._active_popover = None
        self._log_items = []

        os.makedirs(AUTOSTART_DIR, exist_ok=True)
        os.makedirs(CUSTOM_SCRIPTS_DIR, exist_ok=True)

        self._write_helper_scripts()
        self.load_settings()

        self.set_default_size(self.config.get("window_width", 920), self.config.get("window_height", 640))
        if self.config.get("window_maximized", False):
            self.maximize()

        self._build_ui()
        self.migrate_terminal_desktop_files()
        self.load_apps()
        self.load_sched_tasks()
        self._refresh_log_sources()
        self.setup_tray()

        self.connect("close-request", self.on_close_request)
        key_ctrl = Gtk.EventControllerKey.new()
        key_ctrl.connect("key-pressed", self.on_key_pressed)
        self.add_controller(key_ctrl)

        self.refresh_status()
        self.timer_id = GLib.timeout_add_seconds(self.config["refresh_interval"], self.refresh_status)

    def _write_helper_scripts(self):
        wrapper_path = os.path.join(CUSTOM_SCRIPTS_DIR, "minimize_wrapper.sh")
        with open(wrapper_path, "w", encoding="utf-8") as f:
            f.write(MINIMIZE_WRAPPER_SH_SOURCE)
        os.chmod(wrapper_path, 0o755)

        runner_path = os.path.join(CUSTOM_SCRIPTS_DIR, "runner.py")
        with open(runner_path, "w", encoding="utf-8") as f:
            f.write(RUNNER_PY_SOURCE)
        os.chmod(runner_path, 0o755)

    def _build_ui(self):
        if ADW_AVAILABLE:
            self.header = Adw.HeaderBar()
            self.header.set_title_widget(
                Adw.WindowTitle.new(
                    _("Başlangıç Uygulamaları Yöneticisi"),
                    _("Sistem ve Kullanıcı uygulamalarını yönetin"),
                )
            )
        else:
            self.header = Gtk.HeaderBar()
            title_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            title_box.set_valign(Gtk.Align.CENTER)
            t_lbl = Gtk.Label(label=_("Başlangıç Uygulamaları Yöneticisi"))
            t_lbl.add_css_class("heading")
            s_lbl = Gtk.Label(label=_("Sistem ve Kullanıcı uygulamalarını yönetin"))
            s_lbl.add_css_class("dim-label")
            s_lbl.add_css_class("caption")
            title_box.append(t_lbl)
            title_box.append(s_lbl)
            self.header.set_title_widget(title_box)

        self.search_entry = Gtk.SearchEntry()
        self.search_entry.set_placeholder_text(_("Uygulama Ara..."))
        self.search_entry.connect("search-changed", self.on_search_changed)
        self.header.pack_start(self.search_entry)

        if self.tray_available:
            self.btn_tray = Gtk.Button(icon_name="go-down-symbolic")
            self.btn_tray.set_tooltip_text(_("Uygulamayı arka plana (Tray) gizle"))
            self.btn_tray.connect("clicked", self.on_tray_clicked)
            self.header.pack_end(self.btn_tray)

        self.btn_remove = Gtk.Button(icon_name="user-trash-symbolic")
        self.btn_remove.set_tooltip_text(_("Kalıcı olarak sil"))
        self.btn_remove.add_css_class("destructive-action")
        self.btn_remove.set_sensitive(False)
        self.btn_remove.connect("clicked", self.on_remove_clicked)
        self.header.pack_end(self.btn_remove)

        self.btn_stop = Gtk.Button(icon_name="media-playback-stop-symbolic")
        self.btn_stop.set_tooltip_text(_("Çalışan uygulamayı durdur (Kapat)"))
        self.btn_stop.set_sensitive(False)
        self.btn_stop.connect("clicked", self.on_stop_clicked)
        self.header.pack_end(self.btn_stop)

        self.btn_start = Gtk.Button(icon_name="media-playback-start-symbolic")
        self.btn_start.set_tooltip_text(_("Uygulamayı hemen çalıştırarak test et"))
        self.btn_start.set_sensitive(False)
        self.btn_start.connect("clicked", self.on_start_clicked)
        self.header.pack_end(self.btn_start)

        self.btn_open = Gtk.Button(icon_name="folder-open-symbolic")
        self.btn_open.set_tooltip_text(_("Dosya konumunu aç"))
        self.btn_open.set_sensitive(False)
        self.btn_open.connect("clicked", self.on_open_location_clicked)
        self.header.pack_end(self.btn_open)

        self.btn_edit = Gtk.Button(icon_name="document-edit-symbolic")
        self.btn_edit.set_tooltip_text(_("Ayarları düzenle"))
        self.btn_edit.set_sensitive(False)
        self.btn_edit.connect("clicked", self.on_edit_clicked)
        self.header.pack_end(self.btn_edit)

        self.btn_add = Gtk.Button(icon_name="list-add-symbolic")
        self.btn_add.set_tooltip_text(_("Yeni uygulama veya script ekle"))
        self.btn_add.add_css_class("suggested-action")
        self.btn_add.connect("clicked", self.on_add_clicked)
        self.header.pack_end(self.btn_add)

        self.toast_overlay = Adw.ToastOverlay() if ADW_AVAILABLE else _CompatToastOverlay()
        self.toast_overlay.set_vexpand(True)

        hbox_main = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        hbox_main.set_vexpand(True)

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_hexpand(True)
        self.stack.set_vexpand(True)
        self.stack.connect("notify::visible-child-name", self.on_stack_page_changed)

        sidebar = Gtk.StackSidebar()
        sidebar.set_stack(self.stack)
        sidebar.set_size_request(185, -1)

        hbox_main.append(sidebar)
        hbox_main.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        hbox_main.append(self.stack)

        self.toast_overlay.set_child(hbox_main)
        if ADW_AVAILABLE:
            root_vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            root_vbox.append(self.header)
            root_vbox.append(self.toast_overlay)
            self.set_content(root_vbox)
        else:
            self.set_titlebar(self.header)
            self.set_child(self.toast_overlay)

        self._build_apps_page()
        self._build_scheduler_page()
        self._build_logs_page()
        self._build_settings_page()
        self._build_shortcuts_page()
        self._build_about_page()

    def _build_apps_page(self):
        self.paned = Gtk.Paned(orientation=Gtk.Orientation.VERTICAL)
        self.paned.set_position(self.config.get("paned_position", 310))
        self.paned.set_resize_start_child(True)
        self.paned.set_resize_end_child(True)
        self.paned.set_shrink_start_child(False)
        self.paned.set_shrink_end_child(False)

        # User apps pane
        box_user = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box_user.set_margin_top(12)
        box_user.set_margin_bottom(8)
        box_user.set_margin_start(14)
        box_user.set_margin_end(14)

        self.lbl_user_hdr = Gtk.Label(label=_("Kullanıcı Uygulamaları"), xalign=0)
        self.lbl_user_hdr.add_css_class("gsam-section-header")
        self.lbl_user_hdr.add_css_class("accent")
        box_user.append(self.lbl_user_hdr)

        self.listbox_user = Gtk.ListBox()
        self.listbox_user.set_selection_mode(Gtk.SelectionMode.MULTIPLE)
        self.listbox_user.add_css_class("boxed-list")
        self.listbox_user.set_filter_func(self._filter_app_row)
        self.listbox_user.connect("selected-rows-changed", self._on_app_selection_changed, True)

        empty_user = Gtk.Label(label=_("Uygulama bulunamadı"))
        empty_user.add_css_class("dim-label")
        empty_user.set_margin_top(24)
        empty_user.set_margin_bottom(24)
        self.listbox_user.set_placeholder(empty_user)

        scroll_user = Gtk.ScrolledWindow()
        scroll_user.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll_user.set_vexpand(True)
        scroll_user.set_child(self.listbox_user)
        box_user.append(scroll_user)

        # System apps pane
        self.box_sys = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.box_sys.set_margin_top(8)
        self.box_sys.set_margin_bottom(12)
        self.box_sys.set_margin_start(14)
        self.box_sys.set_margin_end(14)

        self.lbl_sys_hdr = Gtk.Label(label=_("Sistem Uygulamaları"), xalign=0)
        self.lbl_sys_hdr.add_css_class("gsam-section-header")
        self.lbl_sys_hdr.add_css_class("warning")
        self.box_sys.append(self.lbl_sys_hdr)

        self.listbox_sys = Gtk.ListBox()
        self.listbox_sys.set_selection_mode(Gtk.SelectionMode.MULTIPLE)
        self.listbox_sys.add_css_class("boxed-list")
        self.listbox_sys.set_filter_func(self._filter_app_row)
        self.listbox_sys.connect("selected-rows-changed", self._on_app_selection_changed, False)

        scroll_sys = Gtk.ScrolledWindow()
        scroll_sys.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll_sys.set_vexpand(True)
        scroll_sys.set_child(self.listbox_sys)
        self.box_sys.append(scroll_sys)

        self.paned.set_start_child(box_user)
        self.paned.set_end_child(self.box_sys)
        self.box_sys.set_visible(self.config.get("show_sys_apps", True))

        self.stack.add_titled(self.paned, "page_apps", _("Başlangıç"))

    def _build_scheduler_page(self):
        self.page_sched = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.page_sched.set_margin_top(14)
        self.page_sched.set_margin_bottom(14)
        self.page_sched.set_margin_start(14)
        self.page_sched.set_margin_end(14)

        if shutil.which("systemctl"):
            toolbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            self.btn_sched_add = Gtk.Button(label=_("Yeni Görev"))
            self.btn_sched_add.add_css_class("suggested-action")
            self.btn_sched_add.connect("clicked", self.on_sched_add)
            toolbar.append(self.btn_sched_add)

            self.btn_sched_run = Gtk.Button(label=_("Şimdi Çalıştır"))
            self.btn_sched_run.set_sensitive(False)
            self.btn_sched_run.connect("clicked", self.on_sched_run)
            toolbar.append(self.btn_sched_run)

            self.btn_sched_logs = Gtk.Button(label=_("Kayıtları Gör"))
            self.btn_sched_logs.set_sensitive(False)
            self.btn_sched_logs.connect("clicked", self.on_sched_view_logs)
            toolbar.append(self.btn_sched_logs)

            self.btn_sched_edit = Gtk.Button(label=_("Düzenle"))
            self.btn_sched_edit.set_sensitive(False)
            self.btn_sched_edit.connect("clicked", self.on_sched_edit)
            toolbar.append(self.btn_sched_edit)

            self.btn_sched_rem = Gtk.Button(label=_("Sil"))
            self.btn_sched_rem.add_css_class("destructive-action")
            self.btn_sched_rem.set_sensitive(False)
            self.btn_sched_rem.connect("clicked", self.on_sched_rem)
            toolbar.append(self.btn_sched_rem)

            self.page_sched.append(toolbar)

            self.listbox_sched = Gtk.ListBox()
            self.listbox_sched.set_selection_mode(Gtk.SelectionMode.MULTIPLE)
            self.listbox_sched.add_css_class("boxed-list")
            self.listbox_sched.connect("selected-rows-changed", self.on_sched_selection_changed)

            empty_sched = Gtk.Label(label=_("Henüz zamanlanmış görev yok"))
            empty_sched.add_css_class("dim-label")
            empty_sched.set_margin_top(32)
            empty_sched.set_margin_bottom(32)
            self.listbox_sched.set_placeholder(empty_sched)

            scroll_sched = Gtk.ScrolledWindow()
            scroll_sched.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            scroll_sched.set_vexpand(True)
            scroll_sched.set_child(self.listbox_sched)
            self.page_sched.append(scroll_sched)
        else:
            if ADW_AVAILABLE and hasattr(Adw, "StatusPage"):
                status_page = Adw.StatusPage()
                status_page.set_icon_name("dialog-warning-symbolic")
                status_page.set_title(_("Zamanlayıcı"))
                status_page.set_description(_("Sisteminizde systemd bulunamadığı için zamanlayıcı kullanılamıyor."))
                self.page_sched.append(status_page)
            else:
                lbl_nosys = Gtk.Label(label=_("Sisteminizde systemd bulunamadığı için zamanlayıcı kullanılamıyor."), wrap=True)
                lbl_nosys.set_vexpand(True)
                self.page_sched.append(lbl_nosys)

        self.stack.add_titled(self.page_sched, "page_sched", _("Zamanlayıcı"))

    def _build_logs_page(self):
        self.page_logs = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.page_logs.set_margin_top(14)
        self.page_logs.set_margin_bottom(14)
        self.page_logs.set_margin_start(14)
        self.page_logs.set_margin_end(14)

        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.logs_model = Gtk.StringList.new([])
        self.logs_dropdown = Gtk.DropDown(model=self.logs_model)
        self.logs_dropdown.set_hexpand(True)
        self.logs_dropdown.connect("notify::selected", lambda *_a: self.refresh_selected_log())
        bar.append(self.logs_dropdown)

        btn_refresh_log = _make_icon_label_button("view-refresh-symbolic", _("Yenile"))
        btn_refresh_log.connect("clicked", lambda _w: self.refresh_selected_log())
        bar.append(btn_refresh_log)

        btn_clear_log = _make_icon_label_button("edit-clear-all-symbolic", _("Kaydı Temizle"))
        btn_clear_log.add_css_class("destructive-action")
        btn_clear_log.connect("clicked", self.on_clear_selected_log)
        bar.append(btn_clear_log)

        self.page_logs.append(bar)

        self.log_text_view = Gtk.TextView()
        self.log_text_view.set_editable(False)
        self.log_text_view.set_cursor_visible(False)
        self.log_text_view.set_monospace(True)
        self.log_text_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.log_text_view.add_css_class("gsam-log-view")

        scroll_log = Gtk.ScrolledWindow()
        scroll_log.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll_log.set_has_frame(True)
        scroll_log.set_vexpand(True)
        scroll_log.set_child(self.log_text_view)
        self.page_logs.append(scroll_log)

        self.stack.add_titled(self.page_logs, "page_logs", _("Kayıtlar"))

    def _build_settings_page(self):
        prefs_page = _make_prefs_page()
        grp_gen = _make_prefs_group(_("Ayarlar"))

        # 1. Refresh interval
        row_int = _make_action_row(title=_("Durum Tarama Sıklığı (Saniye):"))
        spin_int = Gtk.SpinButton.new_with_range(1, 30, 1)
        spin_int.set_valign(Gtk.Align.CENTER)
        spin_int.set_value(self.config["refresh_interval"])
        spin_int.connect("value-changed", self.on_interval_changed)
        row_int.add_suffix(spin_int)
        grp_gen.add(row_int)

        # 2. Always show in tray
        row_tray = _make_action_row(title=_("Sistem Çekmecesinde (Tray) Her Zaman Göster:"))
        self.sw_tray = Gtk.Switch()
        self.sw_tray.set_valign(Gtk.Align.CENTER)
        self.sw_tray.set_active(self.config["tray_always_visible"])
        self.sw_tray.set_sensitive(self.tray_available)
        self.sw_tray.connect("notify::active", self.on_tray_switch_changed)
        row_tray.add_suffix(self.sw_tray)
        row_tray.set_activatable_widget(self.sw_tray)
        grp_gen.add(row_tray)

        # 3. Start minimized in tray at login
        row_tray_login = _make_action_row(title=_("Oturum Açılışında Çekmecede (Tray) Başlat:"))
        self.sw_tray_login = Gtk.Switch()
        self.sw_tray_login.set_valign(Gtk.Align.CENTER)
        self.sw_tray_login.set_active(is_tray_autostart_enabled())
        self.sw_tray_login.set_sensitive(self.tray_available)
        self.sw_tray_login.connect("notify::active", self.on_tray_login_toggled)
        row_tray_login.add_suffix(self.sw_tray_login)
        row_tray_login.set_activatable_widget(self.sw_tray_login)
        grp_gen.add(row_tray_login)

        # 4. Show system apps
        row_sys = _make_action_row(title=_("Sistem Uygulamalarını (Alt Liste) Göster:"))
        sw_show_sys = Gtk.Switch()
        sw_show_sys.set_valign(Gtk.Align.CENTER)
        sw_show_sys.set_active(self.config.get("show_sys_apps", True))
        sw_show_sys.connect("notify::active", self.on_show_sys_changed)
        row_sys.add_suffix(sw_show_sys)
        row_sys.set_activatable_widget(sw_show_sys)
        grp_gen.add(row_sys)

        # 5. Reset window size
        row_reset = _make_action_row(title=_("Pencere Boyutu ve Pozisyonu:"))
        btn_reset = Gtk.Button(label=_("Varsayılan Boyuta Dön"))
        btn_reset.set_valign(Gtk.Align.CENTER)
        btn_reset.connect("clicked", self.on_reset_size_clicked)
        row_reset.add_suffix(btn_reset)
        grp_gen.add(row_reset)

        prefs_page.add(grp_gen)

        if shutil.which("loginctl"):
            grp_linger = _make_prefs_group()
            linger_title = re.sub(r"</?b>", "", _("<b>Gelişmiş Arka Plan İzni (Lingering)</b>"))
            row_linger = _make_action_row(
                title=linger_title,
                subtitle=_("Bilgisayar açıldığında, siz henüz şifre girip oturum açmasanız bile\nzamanlanmış görevlerin (Sistem Açılışında - Boot) çalışabilmesi için gereklidir."),
            )
            self.btn_linger = Gtk.Switch()
            self.btn_linger.set_valign(Gtk.Align.CENTER)
            self._linger_handler = self.btn_linger.connect("notify::active", self.on_linger_toggled)
            row_linger.add_suffix(self.btn_linger)
            row_linger.set_activatable_widget(self.btn_linger)
            grp_linger.add(row_linger)
            prefs_page.add(grp_linger)
            self.check_linger_status()

        self.stack.add_titled(prefs_page, "page_settings", _("Ayarlar"))

    def _build_shortcuts_page(self):
        prefs_page = _make_prefs_page()
        grp = _make_prefs_group(re.sub(r"</?b>", "", _("<b>Klavye Kısayolları</b>")))

        shortcuts_list = [
            ("Ctrl + N", _("Yeni başlangıç uygulaması ekle")),
            ("Ctrl + E", _("Seçili uygulamayı düzenle")),
            ("Ctrl + S", _("Seçili uygulamayı başlat")),
            ("Ctrl + K", _("Seçili uygulamayı durdur (öldür)")),
            ("Ctrl + L", _("Kayıtları Gör")),
            ("Ctrl + F", _("Arama kutusuna odaklan")),
            ("F5", _("Yenile")),
            ("Delete", _("Seçili uygulamayı sil")),
        ]
        for key, desc in shortcuts_list:
            row = _make_action_row(title=desc)
            badge = Gtk.Label(label=key)
            badge.add_css_class("gsam-pill")
            badge.set_valign(Gtk.Align.CENTER)
            row.add_suffix(badge)
            grp.add(row)

        prefs_page.add(grp)
        self.stack.add_titled(prefs_page, "page_shortcuts", _("Klavye Kısayolları"))

    def _build_about_page(self):
        page_about = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        page_about.set_valign(Gtk.Align.CENTER)
        page_about.set_halign(Gtk.Align.CENTER)
        page_about.set_margin_top(32)
        page_about.set_margin_bottom(32)

        img = make_app_icon_image(APP_ICON, 96)
        page_about.append(img)

        lbl_title = Gtk.Label(label=_("Başlangıç Uygulamaları Yöneticisi"))
        lbl_title.add_css_class("title-1")
        page_about.append(lbl_title)

        session_kind = (os.environ.get("XDG_SESSION_TYPE") or ("wayland" if os.environ.get("WAYLAND_DISPLAY") else "x11")).upper()
        lbl_desc = Gtk.Label(
            label=f"{_('Sürüm')}: {VERSION}  •  GTK {Gtk.get_major_version()}.{Gtk.get_minor_version()} ({session_kind})\n{_('Geliştirici')}: Nikolayco"
        )
        lbl_desc.set_justify(Gtk.Justification.CENTER)
        lbl_desc.add_css_class("dim-label")
        page_about.append(lbl_desc)

        links_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        links_box.set_halign(Gtk.Align.CENTER)
        btn_mail = Gtk.LinkButton.new_with_label("mailto:nikolayco@gmail.com", "nikolayco@gmail.com")
        btn_gh = Gtk.LinkButton.new_with_label(
            "https://github.com/Nikolayco/Gnome-Startup-Applications-Manager",
            _("GitHub Sayfası"),
        )
        links_box.append(btn_mail)
        links_box.append(btn_gh)
        page_about.append(links_box)

        self.stack.add_titled(page_about, "page_about", _("Hakkında"))

    def show_toast(self, message):
        if hasattr(self, "toast_overlay"):
            if ADW_AVAILABLE and hasattr(self.toast_overlay, "add_toast"):
                self.toast_overlay.add_toast(Adw.Toast.new(message))
            elif hasattr(self.toast_overlay, "show_message"):
                self.toast_overlay.show_message(message)

    # -----------------------------------------------------------------------
    # HeaderBar / Stack / Settings State
    # -----------------------------------------------------------------------

    def on_stack_page_changed(self, stack, _param):
        page = stack.get_visible_child_name()
        is_main = (page == "page_apps")
        for w in (self.search_entry, self.btn_add, self.btn_edit, self.btn_open, self.btn_start, self.btn_stop, self.btn_remove):
            w.set_visible(is_main)
        if page == "page_logs":
            self._refresh_log_sources()

    def load_settings(self):
        self.settings_file = os.path.join(CUSTOM_SCRIPTS_DIR, "settings.json")
        self.config = {
            "refresh_interval": 3,
            "tray_always_visible": False,
            "show_sys_apps": True,
            "window_width": 920,
            "window_height": 640,
            "window_maximized": False,
            "paned_position": 310,
        }
        if os.path.exists(self.settings_file):
            try:
                with open(self.settings_file, "r", encoding="utf-8") as f:
                    self.config.update(json.load(f))
            except Exception:
                pass

    def save_settings(self):
        try:
            os.makedirs(CUSTOM_SCRIPTS_DIR, exist_ok=True)
            with open(self.settings_file, "w", encoding="utf-8") as f:
                json.dump(self.config, f, indent=2)
        except OSError:
            pass

    def on_interval_changed(self, spin):
        self.config["refresh_interval"] = int(spin.get_value())
        self.save_settings()
        if getattr(self, "timer_id", None):
            GLib.source_remove(self.timer_id)
        self.timer_id = GLib.timeout_add_seconds(self.config["refresh_interval"], self.refresh_status)

    def on_show_sys_changed(self, switch, _gparam):
        self.config["show_sys_apps"] = switch.get_active()
        self.save_settings()
        self.box_sys.set_visible(self.config["show_sys_apps"])

    def on_tray_switch_changed(self, switch, _gparam):
        self.config["tray_always_visible"] = switch.get_active()
        self.save_settings()
        if self.config["tray_always_visible"]:
            self._ensure_tray_helper()
            self._send_tray_cmd({"op": "status", "active": True})
        elif self.get_visible():
            self._send_tray_cmd({"op": "status", "active": False})

    def on_tray_login_toggled(self, switch, _gparam):
        set_tray_autostart_enabled(switch.get_active())

    def on_reset_size_clicked(self, _widget):
        self.unmaximize()
        self.set_default_size(920, 640)
        self.paned.set_position(310)
        self.config["window_width"] = 920
        self.config["window_height"] = 640
        self.config["window_maximized"] = False
        self.config["paned_position"] = 310
        self.save_settings()

    def _persist_window_geometry(self):
        try:
            is_max = self.is_maximized()
            self.config["window_maximized"] = bool(is_max)
            alloc_w, alloc_h = self.get_width(), self.get_height()
            if not is_max and alloc_w > 200 and alloc_h > 200:
                self.config["window_width"] = alloc_w
                self.config["window_height"] = alloc_h
            if alloc_w > 200 and alloc_h > 200 and self.paned.get_position() > 40:
                self.config["paned_position"] = self.paned.get_position()
            self.save_settings()
        except Exception:
            pass

    def on_close_request(self, _win):
        self._persist_window_geometry()
        self._shutdown_tray_helper()
        if getattr(self, "timer_id", None):
            GLib.source_remove(self.timer_id)
            self.timer_id = None
        app = self.get_application()
        if app is not None:
            app.quit()
        return False

    # -----------------------------------------------------------------------
    # Isolated Tray Helper IPC (GTK 3 + AyatanaAppIndicator3 subprocess)
    # -----------------------------------------------------------------------

    def setup_tray(self):
        if not self.tray_available:
            return
        if self.config.get("tray_always_visible", False) or self.start_in_tray:
            self._ensure_tray_helper()
            self._send_tray_cmd({"op": "status", "active": True})
            self.update_tray_menu()

    def _ensure_tray_helper(self):
        if not self.tray_available:
            return False
        if self.tray_proc is not None and self.tray_proc.poll() is None:
            return True
        try:
            self.tray_proc = subprocess.Popen(
                [sys.executable, os.path.abspath(__file__), "--tray-helper"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1,
            )
            threading.Thread(target=self._read_tray_events, args=(self.tray_proc,), daemon=True).start()
            self.update_tray_menu()
            return True
        except Exception:
            self.tray_proc = None
            return False

    def _send_tray_cmd(self, payload):
        proc = self.tray_proc
        if proc is None or proc.poll() is not None or proc.stdin is None:
            return
        try:
            proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            proc.stdin.flush()
        except Exception:
            pass

    def _shutdown_tray_helper(self):
        proc = self.tray_proc
        self.tray_proc = None
        if proc is not None and proc.poll() is None:
            try:
                if proc.stdin:
                    proc.stdin.close()
                proc.terminate()
            except Exception:
                pass

    def _read_tray_events(self, proc):
        if proc.stdout is None:
            return
        for raw in proc.stdout:
            line = raw.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
                GLib.idle_add(self._handle_tray_event, msg)
            except Exception:
                continue

    def _handle_tray_event(self, msg):
        ev = msg.get("event")
        if ev == "show":
            self.restore_from_tray()
        elif ev == "quit":
            self.on_close_request(self)
        elif ev == "launch":
            target_id = msg.get("id", "")
            for row in self._iter_listbox_rows(self.listbox_user):
                if row.app_data.filename == target_id:
                    self._launch_app_entry(row.app_data)
                    break
        return False

    def update_tray_menu(self):
        if self.tray_proc is None or self.tray_proc.poll() is not None:
            return
        items = [
            {"id": row.app_data.filename, "name": row.app_data.name}
            for row in self._iter_listbox_rows(self.listbox_user)
        ]
        labels = {
            "quick_launch": _("-- Hızlı Başlat --"),
            "empty": _("Uygulama bulunamadı"),
            "open_mgr": _("⚙️ Yöneticiyi Aç"),
            "quit": _("❌ Çıkış Yap"),
        }
        self._send_tray_cmd({"op": "menu", "labels": labels, "items": items})

    def on_tray_clicked(self, _widget):
        if self._ensure_tray_helper():
            self._send_tray_cmd({"op": "status", "active": True})
            self.update_tray_menu()
            self.set_visible(False)

    def restore_from_tray(self):
        self.set_visible(True)
        self.present()
        if not self.config.get("tray_always_visible", False):
            self._send_tray_cmd({"op": "status", "active": False})

    # -----------------------------------------------------------------------
    # Keyboard Shortcuts (with Editable focus guard)
    # -----------------------------------------------------------------------

    def on_key_pressed(self, _ctrl, keyval, _keycode, state):
        keyname = Gdk.keyval_name(keyval) or ""
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        page = self.stack.get_visible_child_name()
        focus = self.get_focus()
        in_text_input = isinstance(focus, (Gtk.Editable, Gtk.TextView))

        if keyname == "F5":
            self.load_apps()
            self.load_sched_tasks()
            self.refresh_status()
            if page == "page_logs":
                self.refresh_selected_log()
            return True

        if ctrl:
            low = keyname.lower()
            if low == "f":
                if page != "page_apps":
                    self.stack.set_visible_child_name("page_apps")
                self.search_entry.grab_focus()
                return True
            if low == "l":
                if page == "page_apps":
                    rows = self._get_selected_app_rows()
                    if rows:
                        self.open_logs_for(rows[0].app_data.filename, is_sched=False)
                        return True
                elif page == "page_sched" and hasattr(self, "listbox_sched"):
                    srows = self.listbox_sched.get_selected_rows()
                    if srows:
                        self.open_logs_for(srows[0].task_data["id"], is_sched=True)
                        return True
                self.stack.set_visible_child_name("page_logs")
                return True
            if page == "page_apps":
                if low == "n":
                    self.on_add_clicked(None)
                    return True
                if low == "e" and len(self._get_selected_app_rows()) == 1:
                    self.on_edit_clicked(None)
                    return True
                if low == "s" and self._get_selected_app_rows():
                    self.on_start_clicked(None)
                    return True
                if low == "k" and self._get_selected_app_rows():
                    self.on_stop_clicked(None)
                    return True
            elif page == "page_sched" and hasattr(self, "listbox_sched"):
                srows = self.listbox_sched.get_selected_rows()
                if low == "n":
                    self.on_sched_add(None)
                    return True
                if low == "e" and len(srows) == 1:
                    self.on_sched_edit(None)
                    return True
                if low == "s" and srows:
                    self.on_sched_run(None)
                    return True
        elif keyname == "Delete" and not in_text_input:
            if page == "page_apps" and self._get_selected_app_rows():
                self.on_remove_clicked(None)
                return True
            if page == "page_sched" and hasattr(self, "listbox_sched") and self.listbox_sched.get_selected_rows():
                self.on_sched_rem(None)
                return True
        return False

    # -----------------------------------------------------------------------
    # .desktop Parsing, Non-Destructive Toggle, Migration & Writing
    # -----------------------------------------------------------------------

    def toggle_desktop_entry(self, filename, enabled):
        """Toggle Hidden / X-GNOME-Autostart-enabled in-place without clobbering
        foreign/system keys or wrapping system daemons in runner.py."""
        os.makedirs(AUTOSTART_DIR, exist_ok=True)
        user_path = os.path.join(AUTOSTART_DIR, filename)
        sys_path = os.path.join(SYS_AUTOSTART_DIR, filename)
        src_path = user_path if os.path.exists(user_path) else sys_path

        lines = []
        if os.path.exists(src_path):
            try:
                with open(src_path, "r", encoding="utf-8", errors="ignore") as f:
                    lines = f.readlines()
            except OSError:
                lines = []

        en_str = "true" if enabled else "false"
        hidden_str = "false" if enabled else "true"

        if not lines:
            content = (
                f"[Desktop Entry]\nType=Application\nName={filename.replace('.desktop', '')}\n"
                f"Hidden={hidden_str}\nX-GNOME-Autostart-enabled={en_str}\n"
            )
            with open(user_path, "w", encoding="utf-8") as f:
                f.write(content)
            return user_path

        out_lines = []
        in_desktop_entry = False
        saw_desktop_entry = False
        wrote_hidden = False
        wrote_enabled = False

        for line in lines:
            stripped = line.strip()
            if stripped.startswith("[") and stripped.endswith("]"):
                if in_desktop_entry:
                    if not wrote_hidden:
                        out_lines.append(f"Hidden={hidden_str}\n")
                        wrote_hidden = True
                    if not wrote_enabled:
                        out_lines.append(f"X-GNOME-Autostart-enabled={en_str}\n")
                        wrote_enabled = True
                in_desktop_entry = (stripped == "[Desktop Entry]")
                if in_desktop_entry:
                    saw_desktop_entry = True
                out_lines.append(line)
                continue

            if in_desktop_entry:
                low = stripped.lower()
                if low.startswith("hidden="):
                    if not wrote_hidden:
                        out_lines.append(f"Hidden={hidden_str}\n")
                        wrote_hidden = True
                    continue
                if low.startswith("x-gnome-autostart-enabled="):
                    if not wrote_enabled:
                        out_lines.append(f"X-GNOME-Autostart-enabled={en_str}\n")
                        wrote_enabled = True
                    continue
                if low.startswith("x-cinnamon-autostart-enabled="):
                    out_lines.append(f"X-Cinnamon-Autostart-enabled={en_str}\n")
                    continue
            out_lines.append(line)

        if saw_desktop_entry and in_desktop_entry:
            if out_lines and not out_lines[-1].endswith("\n"):
                out_lines[-1] += "\n"
            if not wrote_hidden:
                out_lines.append(f"Hidden={hidden_str}\n")
            if not wrote_enabled:
                out_lines.append(f"X-GNOME-Autostart-enabled={en_str}\n")
        elif not saw_desktop_entry:
            out_lines.insert(0, "[Desktop Entry]\n")
            out_lines.append(f"Hidden={hidden_str}\nX-GNOME-Autostart-enabled={en_str}\n")

        with open(user_path, "w", encoding="utf-8") as f:
            f.writelines(out_lines)
        return user_path

    def parse_desktop_file(self, path):
        default_name = os.path.basename(path).replace(".desktop", "")
        raw_name = default_name
        localized_name = None
        cmd, raw_comment, localized_comment = "", "", None
        hidden, icon, terminal, delay, term_size = False, "application-x-executable", False, 0, "normal"
        gsam_cmd, gsam_terminal, gsam_term_size = None, None, None
        extra_keys = {}
        preserved_key_names = (
            "OnlyShowIn", "NotShowIn", "Path", "StartupNotify",
            "NoDisplay", "AutostartCondition", "X-GNOME-Autostart-Phase",
        )
        lang_code = (_LANG or "en").lower()

        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                in_desktop_entry = None
                for raw_line in f:
                    line = raw_line.strip()
                    if not line or line.startswith("#"):
                        continue
                    if line.startswith("[") and line.endswith("]"):
                        in_desktop_entry = (line == "[Desktop Entry]")
                        continue
                    if in_desktop_entry is False:
                        continue
                    if "=" not in line:
                        continue
                    key, val = line.split("=", 1)
                    key_s = key.strip()
                    low_key = key_s.lower()

                    if key_s == "Name":
                        raw_name = val
                    elif key_s.startswith("Name[") and key_s.endswith("]"):
                        tag = key_s[5:-1].split("@")[0].split(".")[0].lower()
                        if tag == lang_code or tag.split("_")[0] == lang_code:
                            if localized_name is None or tag == lang_code:
                                localized_name = val
                    elif key_s == "Exec":
                        cmd = decode_desktop_value(val).replace("%%", "%")
                    elif key_s == "Comment":
                        raw_comment = val
                    elif key_s.startswith("Comment[") and key_s.endswith("]"):
                        tag = key_s[8:-1].split("@")[0].split(".")[0].lower()
                        if tag == lang_code or tag.split("_")[0] == lang_code:
                            if localized_comment is None or tag == lang_code:
                                localized_comment = val
                    elif key_s == "Icon":
                        icon = val.strip() or "application-x-executable"
                    elif key_s in ("X-GNOME-Autostart-Delay", "X-Cinnamon-Autostart-Delay"):
                        try:
                            delay = int(val.strip())
                        except ValueError:
                            pass
                    elif low_key == "terminal" and val.strip().lower() == "true":
                        terminal = True
                    elif (low_key == "hidden" and val.strip().lower() == "true") or (
                        low_key in ("x-gnome-autostart-enabled", "x-cinnamon-autostart-enabled")
                        and val.strip().lower() == "false"
                    ):
                        hidden = True
                    elif key_s == "X-GSAM-Cmd":
                        gsam_cmd = val
                    elif key_s == "X-GSAM-Terminal":
                        gsam_terminal = val.strip().lower()
                    elif key_s == "X-GSAM-TermSize":
                        gsam_term_size = val.strip()
                    elif key_s in preserved_key_names:
                        extra_keys[key_s] = val
        except Exception:
            pass

        name = localized_name if localized_name else raw_name
        comment = localized_comment if localized_comment is not None else raw_comment

        if gsam_cmd is not None:
            cmd = decode_desktop_value(gsam_cmd)
            if gsam_terminal is not None:
                terminal = (gsam_terminal == "true")
            if gsam_term_size is not None:
                term_size = gsam_term_size
        else:
            safe_name = "".join([c for c in name if c.isalnum()])
            wrapper_path = os.path.join(CUSTOM_SCRIPTS_DIR, "minimize_wrapper.sh")

            prefix1 = f'gnome-terminal --title="MINIMIZE_{safe_name}" -- bash -c "{wrapper_path} \'{safe_name}\' '
            prefix2 = f'gnome-terminal --title="MINIMIZE_{safe_name}" -- bash -c "{wrapper_path} \'MINIMIZE_{safe_name}\' '
            prefix3 = f'gnome-terminal --title="MINIMIZE_{safe_name}" -- bash -c "xdotool search --sync --name \\\'MINIMIZE_{safe_name}\\\' windowminimize; '
            prefix4 = 'gnome-terminal -- bash -c "sleep 0.4 && xdotool getactivewindow windowminimize; '
            prefix5 = 'gnome-terminal -- bash -c "xdotool getactivewindow windowminimize; '
            prefix_new_min = f'gnome-terminal --title="MINIMIZE_{safe_name}" -- '

            if cmd.startswith("gnome-terminal --maximize -- "):
                cmd = cmd.replace("gnome-terminal --maximize -- ", "", 1)
                term_size = "maximize"
                terminal = True
            elif cmd.startswith(prefix1) and cmd.endswith('"'):
                cmd = cmd[len(prefix1):-1]
                term_size = "minimize"
                terminal = True
            elif cmd.startswith(prefix2) and cmd.endswith('"'):
                cmd = cmd[len(prefix2):-1]
                term_size = "minimize"
                terminal = True
            elif cmd.startswith(prefix3) and cmd.endswith('"'):
                cmd = cmd[len(prefix3):-1]
                term_size = "minimize"
                terminal = True
            elif cmd.startswith(prefix4) and cmd.endswith('"'):
                cmd = cmd[len(prefix4):-1]
                term_size = "minimize"
                terminal = True
            elif cmd.startswith(prefix5) and cmd.endswith('"'):
                cmd = cmd[len(prefix5):-1]
                term_size = "minimize"
                terminal = True
            elif cmd.startswith(prefix_new_min):
                cmd = cmd.replace(prefix_new_min, "", 1)
                term_size = "minimize"
                terminal = True
            elif cmd.startswith("gnome-terminal -- "):
                cmd = cmd.replace("gnome-terminal -- ", "", 1)
                term_size = "normal"
                terminal = True
            elif cmd.startswith("x-terminal-emulator -e "):
                cmd = cmd.replace("x-terminal-emulator -e ", "", 1).strip('"')
                term_size = "normal"
                terminal = True
            elif cmd.startswith("xfce4-terminal -e "):
                cmd = cmd.replace("xfce4-terminal -e ", "", 1).strip('"')
                term_size = "normal"
                terminal = True
            elif cmd.startswith("xterm -e "):
                cmd = cmd.replace("xterm -e ", "", 1).strip('"')
                term_size = "normal"
                terminal = True

            while "runner.py" in cmd:
                try:
                    parts = shlex.split(cmd)
                    idx = -1
                    for i, p in enumerate(parts):
                        if "runner.py" in p:
                            idx = i
                            break
                    if idx != -1 and len(parts) > idx + 2:
                        base_cmd = parts[idx + 2]
                        if "minimize_wrapper.sh" in base_cmd:
                            m_parts = shlex.split(base_cmd)
                            if len(m_parts) >= 3:
                                cmd = " ".join(m_parts[2:])
                            else:
                                cmd = base_cmd
                        else:
                            cmd = base_cmd
                    else:
                        break
                except Exception:
                    if "runner.py" in cmd:
                        try:
                            cmd = cmd.split("runner.py")[1].split(".pid")[1].split(".log")[0].strip().strip('"').strip("'")
                        except Exception:
                            break
                    break

        is_sys_actual = os.path.exists(os.path.join(SYS_AUTOSTART_DIR, os.path.basename(path)))
        return AutostartApp(
            os.path.basename(path), name, cmd, comment, hidden, is_sys_actual,
            path, icon, terminal, delay, term_size, extra_keys=extra_keys,
        )

    def migrate_terminal_desktop_files(self):
        if not os.path.isdir(AUTOSTART_DIR):
            return
        for fname in os.listdir(AUTOSTART_DIR):
            if not fname.endswith(".desktop") or fname.startswith("gsam-"):
                continue
            path = os.path.join(AUTOSTART_DIR, fname)
            try:
                with open(path, "r", encoding="utf-8", errors="ignore") as f:
                    content = f.read()
            except OSError:
                continue
            if "X-GSAM-Cmd=" in content:
                continue
            exec_line = None
            for line in content.splitlines():
                if line.startswith("Exec="):
                    exec_line = line.split("=", 1)[1]
                    break
            if not exec_line or "runner.py" not in exec_line:
                continue
            try:
                app = self.parse_desktop_file(path)
                if not app.cmd:
                    continue
                self.write_desktop_file(
                    app.filename, app.name, app.cmd, app.comment,
                    app.terminal, app.term_size, app.delay, app.enabled, app.icon,
                )
            except Exception:
                continue

    def write_desktop_file(self, filename, name, cmd, comment, terminal, term_size, delay, enabled, icon="application-x-executable", extra_keys=None):
        os.makedirs(AUTOSTART_DIR, exist_ok=True)
        path = os.path.join(AUTOSTART_DIR, filename)

        if extra_keys is None:
            src_existing = path if os.path.exists(path) else os.path.join(SYS_AUTOSTART_DIR, filename)
            if os.path.exists(src_existing):
                try:
                    extra_keys = self.parse_desktop_file(src_existing).extra_keys
                except Exception:
                    extra_keys = {}
            else:
                extra_keys = {}

        pid_dir = os.path.join(CUSTOM_SCRIPTS_DIR, "pids")
        os.makedirs(pid_dir, exist_ok=True)
        pid_file = os.path.join(pid_dir, f"{filename}.pid")
        runner_path = os.path.join(CUSTOM_SCRIPTS_DIR, "runner.py")

        safe_name = "".join([c for c in name if c.isalnum()]) or "GSAM"

        if terminal and term_size == "minimize":
            wrapper_path = os.path.join(CUSTOM_SCRIPTS_DIR, "minimize_wrapper.sh")
            base_cmd = f"{shlex.quote(wrapper_path)} 'MINIMIZE_{safe_name}' bash -c {shlex.quote(cmd)}"
        else:
            base_cmd = cmd

        log_dir = os.path.join(CUSTOM_SCRIPTS_DIR, "logs")
        os.makedirs(log_dir, exist_ok=True)
        log_file = os.path.join(log_dir, f"{filename}.log")
        terminal_flag = "1" if terminal else "0"
        runner_exec = f"python3 {shlex.quote(runner_path)} {shlex.quote(pid_file)} {shlex.quote(base_cmd)} {shlex.quote(log_file)} {terminal_flag}"

        if terminal:
            term = detect_terminal_emulator()
            if term in ("gnome-terminal", "ptyxis", "kgx"):
                if term == "gnome-terminal" and term_size == "maximize":
                    final_cmd = f"gnome-terminal --maximize -- {runner_exec}"
                elif term == "gnome-terminal" and term_size == "minimize":
                    final_cmd = f'gnome-terminal --title="MINIMIZE_{safe_name}" -- {runner_exec}'
                elif term == "ptyxis" and term_size == "maximize":
                    final_cmd = f"ptyxis --maximize -- {runner_exec}"
                else:
                    final_cmd = f"{term} -- {runner_exec}"
            elif term in ("konsole", "kitty", "alacritty", "xterm"):
                final_cmd = f"{term} -e {runner_exec}"
            else:
                final_cmd = f"{term} -e {shlex.quote(runner_exec)}"
        else:
            final_cmd = runner_exec

        encoded_exec = encode_desktop_value(final_cmd.replace("%", "%%"))
        icon_val = (icon or "application-x-executable").strip()
        en_str = "true" if enabled else "false"
        hidden_str = "false" if enabled else "true"
        clean_name = name.replace("\n", " ").strip()
        clean_comment = (comment or "").replace("\n", " ").strip()
        content = (
            f"[Desktop Entry]\nType=Application\nName={clean_name}\nExec={encoded_exec}\n"
            f"Comment={clean_comment}\nIcon={icon_val}\nTerminal=false\n"
            f"Hidden={hidden_str}\nX-GNOME-Autostart-enabled={en_str}\n"
        )
        if delay > 0:
            content += f"X-GNOME-Autostart-Delay={delay}\n"
        for k, v in (extra_keys or {}).items():
            if k in (
                "OnlyShowIn", "NotShowIn", "Path", "StartupNotify",
                "NoDisplay", "AutostartCondition", "X-GNOME-Autostart-Phase",
            ):
                content += f"{k}={v}\n"
        content += f"X-GSAM-Cmd={encode_desktop_value(cmd)}\n"
        content += f"X-GSAM-Terminal={'true' if terminal else 'false'}\n"
        content += f"X-GSAM-TermSize={term_size or 'normal'}\n"
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)

    def save_custom_script(self, filename, code):
        os.makedirs(CUSTOM_SCRIPTS_DIR, exist_ok=True)
        script_path = os.path.join(CUSTOM_SCRIPTS_DIR, filename.replace(".desktop", ".sh"))
        with open(script_path, "w", encoding="utf-8") as f:
            f.write("#!/usr/bin/env bash\n" + code + "\n")
        os.chmod(script_path, 0o755)
        return script_path

    # -----------------------------------------------------------------------
    # Startup List Management & Actions
    # -----------------------------------------------------------------------

    @staticmethod
    def _clear_listbox(listbox):
        while True:
            row = listbox.get_first_child()
            if row is None:
                break
            listbox.remove(row)

    @staticmethod
    def _iter_listbox_rows(listbox):
        rows = []
        child = listbox.get_first_child()
        while child is not None:
            if isinstance(child, (StartupAppRow, ScheduledTaskRow)):
                rows.append(child)
            child = child.get_next_sibling()
        return rows

    def load_apps(self):
        self._clear_listbox(self.listbox_user)
        self._clear_listbox(self.listbox_sys)

        paths = []
        if os.path.exists(AUTOSTART_DIR):
            paths.extend(glob.glob(os.path.join(AUTOSTART_DIR, "*.desktop")))
        if os.path.exists(SYS_AUTOSTART_DIR):
            paths.extend(glob.glob(os.path.join(SYS_AUTOSTART_DIR, "*.desktop")))

        seen = {}
        for p in paths:
            fname = os.path.basename(p)
            if fname == TRAY_AUTOSTART_FILENAME:
                continue
            if fname not in seen:
                user_override = os.path.join(AUTOSTART_DIR, fname)
                seen[fname] = user_override if os.path.exists(user_override) else p

        all_apps = []
        for _fname, path in seen.items():
            app = self.parse_desktop_file(path)
            if app.cmd:
                all_apps.append(app)
        all_apps.sort(key=lambda x: x.name.lower())

        user_count = 0
        sys_count = 0
        for app in all_apps:
            row = StartupAppRow(
                app,
                on_toggle=self._on_app_row_toggled,
                on_edit=lambda r: self._open_edit_dialog(r.app_data),
                on_context_menu=self._on_app_row_context_menu,
            )
            if app.is_sys:
                self.listbox_sys.append(row)
                sys_count += 1
            else:
                self.listbox_user.append(row)
                user_count += 1

        self.lbl_user_hdr.set_text(f"{_('Kullanıcı Uygulamaları')} ({user_count})")
        self.lbl_sys_hdr.set_text(f"{_('Sistem Uygulamaları')} ({sys_count})")
        self._update_app_action_sensitivity()
        self.update_tray_menu()
        self._refresh_log_sources()

    def _filter_app_row(self, row):
        if not isinstance(row, StartupAppRow):
            return True
        a = row.app_data
        return matches_app_search(self.search_entry.get_text(), a.name, a.cmd, a.comment)

    def on_search_changed(self, _entry):
        self.listbox_user.invalidate_filter()
        self.listbox_sys.invalidate_filter()

    def _get_selected_app_rows(self):
        u_rows = self.listbox_user.get_selected_rows()
        if u_rows:
            return u_rows
        return self.listbox_sys.get_selected_rows()

    def _on_app_selection_changed(self, listbox, is_user):
        rows = listbox.get_selected_rows()
        if rows:
            other = self.listbox_sys if is_user else self.listbox_user
            other.unselect_all()
        self._update_app_action_sensitivity()

    def _update_app_action_sensitivity(self):
        rows = self._get_selected_app_rows()
        has_sel = len(rows) > 0
        self.btn_remove.set_sensitive(has_sel)
        self.btn_edit.set_sensitive(len(rows) == 1)
        self.btn_open.set_sensitive(len(rows) == 1)
        if has_sel:
            self.btn_stop.set_sensitive(any(r.is_running for r in rows))
            self.btn_start.set_sensitive(not all(r.is_running for r in rows))
        else:
            self.btn_stop.set_sensitive(False)
            self.btn_start.set_sensitive(False)

    def _on_app_row_toggled(self, row: StartupAppRow, enabled: bool):
        new_path = self.toggle_desktop_entry(row.app_data.filename, enabled)
        row.app_data.enabled = enabled
        row.app_data.hidden = not enabled
        row.app_data.path = new_path

    def _popup_context_menu(self, parent_widget, x, y, items):
        if self._active_popover is not None:
            self._active_popover.popdown()
            self._active_popover.unparent()
            self._active_popover = None

        pop = Gtk.Popover()
        pop.set_has_arrow(False)
        pop.set_parent(parent_widget)
        rect = Gdk.Rectangle()
        rect.x = int(x)
        rect.y = int(y)
        rect.width = 1
        rect.height = 1
        pop.set_pointing_to(rect)

        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        vbox.set_margin_top(4)
        vbox.set_margin_bottom(4)
        vbox.set_margin_start(4)
        vbox.set_margin_end(4)

        for entry in items:
            if entry is None:
                vbox.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
                continue
            icon_name, label, callback, sensitive = entry
            btn = Gtk.Button()
            btn.add_css_class("flat")
            btn.set_sensitive(sensitive)
            hb = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            hb.append(Gtk.Image.new_from_icon_name(icon_name))
            hb.append(Gtk.Label(label=label, xalign=0))
            btn.set_child(hb)

            def _make_cb(cb):
                def _on_click(_b):
                    pop.popdown()
                    cb()
                return _on_click

            btn.connect("clicked", _make_cb(callback))
            vbox.append(btn)

        pop.set_child(vbox)
        pop.connect("closed", lambda p: (p.unparent(), setattr(self, "_active_popover", None) if self._active_popover is p else None))
        self._active_popover = pop
        pop.popup()

    def _on_app_row_context_menu(self, row: StartupAppRow, x, y):
        parent_lb = self.listbox_user if not row.app_data.is_sys else self.listbox_sys
        if row not in parent_lb.get_selected_rows():
            parent_lb.unselect_all()
            parent_lb.select_row(row)

        rows = self._get_selected_app_rows()
        any_running = any(r.is_running for r in rows)
        all_running = all(r.is_running for r in rows)

        self._popup_context_menu(
            row, x, y,
            [
                ("media-playback-start-symbolic", _("Başlat"), lambda: self.on_start_clicked(None), not all_running),
                ("media-playback-stop-symbolic", _("Durdur"), lambda: self.on_stop_clicked(None), any_running),
                ("text-x-generic-symbolic", _("Kayıtları Gör"), lambda: self.open_logs_for(row.app_data.filename, is_sched=False), len(rows) == 1),
                ("document-edit-symbolic", _("Düzenle"), lambda: self.on_edit_clicked(None), len(rows) == 1),
                ("user-trash-symbolic", _("Sil"), lambda: self.on_remove_clicked(None), True),
                None,
                ("folder-open-symbolic", _("Dosya Konumunu Aç"), lambda: self.on_open_location_clicked(None), len(rows) == 1),
            ],
        )

    def on_add_clicked(self, _widget):
        def _save(data):
            file_id = generate_unique_desktop_filename(data["name"], AUTOSTART_DIR, SYS_AUTOSTART_DIR)
            cmd = self.save_custom_script(file_id, data["cmd"]) if data["is_code"] else data["cmd"]
            self.write_desktop_file(
                file_id, data["name"], cmd, data["comment"],
                data["terminal"], data["term_size"], data["delay"], True, icon=data["icon"],
            )
            self.load_apps()
            self.refresh_status()

        dlg = AppDialog(self, _("Yeni Başlangıç Öğesi Ekle"), on_save=_save)
        dlg.present()

    def on_edit_clicked(self, _widget):
        rows = self._get_selected_app_rows()
        if len(rows) == 1:
            self._open_edit_dialog(rows[0].app_data)

    def _open_edit_dialog(self, app: AutostartApp):
        fresh_app = self.parse_desktop_file(app.path) if os.path.exists(app.path) else app

        def _save(data):
            cmd = self.save_custom_script(fresh_app.filename, data["cmd"]) if data["is_code"] else data["cmd"]
            self.write_desktop_file(
                fresh_app.filename, data["name"], cmd, data["comment"],
                data["terminal"], data["term_size"], data["delay"],
                fresh_app.enabled, icon=data["icon"], extra_keys=fresh_app.extra_keys,
            )
            self.load_apps()
            self.refresh_status()

        dlg = AppDialog(self, _("Öğeyi Düzenle"), app=fresh_app, on_save=_save)
        dlg.present()

    def on_open_location_clicked(self, _widget):
        rows = self._get_selected_app_rows()
        if rows:
            open_folder_native(os.path.dirname(rows[0].app_data.path))

    def _build_launch_argv(self, app: AutostartApp):
        exec_cmd = None
        has_gsam_cmd = False
        if app.path and os.path.exists(app.path):
            try:
                with open(app.path, "r", encoding="utf-8", errors="ignore") as f:
                    in_de = None
                    for raw_line in f:
                        line = raw_line.strip()
                        if line.startswith("[") and line.endswith("]"):
                            in_de = (line == "[Desktop Entry]")
                            continue
                        if in_de is False:
                            continue
                        if line.startswith("Exec=") and exec_cmd is None:
                            exec_cmd = decode_desktop_value(line.split("=", 1)[1])
                        elif line.startswith("X-GSAM-Cmd="):
                            has_gsam_cmd = True
            except OSError:
                exec_cmd = None

        if exec_cmd:
            unescaped = exec_cmd.replace("%%", "%")
            tokens = shlex.split(unescaped)
            if not has_gsam_cmd and "runner.py" not in unescaped:
                tokens = [t for t in tokens if not re.fullmatch(r"%[a-zA-Z]", t)]
            return tokens

        if not app.cmd:
            return []
        tokens = [t for t in shlex.split(app.cmd) if not re.fullmatch(r"%[a-zA-Z]", t)]
        if app.terminal:
            term = detect_terminal_emulator()
            if term in ("gnome-terminal", "ptyxis", "kgx"):
                return [term, "--", *tokens]
            if term in ("konsole", "kitty", "alacritty", "xterm"):
                return [term, "-e", *tokens]
            return [term, "-e", " ".join(shlex.quote(t) for t in tokens)]
        return tokens

    def _launch_app_entry(self, app: AutostartApp):
        try:
            argv = self._build_launch_argv(app)
            if not argv:
                return
            subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception as e:
            show_error_dialog(self, _("Çalıştırma Hatası!"), str(e))

    def on_start_clicked(self, _widget):
        rows = self._get_selected_app_rows()
        for r in rows:
            if not r.is_running:
                self._launch_app_entry(r.app_data)
        GLib.timeout_add(350, self.refresh_status)

    def on_stop_clicked(self, _widget):
        rows = self._get_selected_app_rows()
        try:
            res = subprocess.run(["ps", "-eo", "pid,ppid,%cpu,rss,args="], stdout=subprocess.PIPE, text=True, timeout=3)
            procs, _ = parse_ps_table(res.stdout)
        except Exception:
            procs = {}

        for r in rows:
            stop_app_process(r.app_data.filename, r.app_data.cmd, procs_by_pid=procs)
        GLib.timeout_add(300, self.refresh_status)

    def on_remove_clicked(self, _widget):
        rows = self._get_selected_app_rows()
        if not rows:
            return

        # Special safe handling when a single system entry also has a user override
        if len(rows) == 1 and rows[0].app_data.is_sys:
            app = rows[0].app_data
            user_override = os.path.join(AUTOSTART_DIR, app.filename)
            sys_file = os.path.join(SYS_AUTOSTART_DIR, app.filename)
            if os.path.exists(user_override) and os.path.exists(sys_file):
                def _on_sys_choice(resp):
                    if resp == "reset":
                        try:
                            os.remove(user_override)
                        except OSError:
                            pass
                        cleanup_entry_artifacts(app.filename, cmd=app.cmd)
                        self.load_apps()
                    elif resp == "root_del":
                        self._delete_app_rows(rows, delete_sys=True)

                present_confirm_dialog(
                    self,
                    _("Bu öğeyi silmek istediğinize emin misiniz?"),
                    app.name,
                    responses=[
                        ("cancel", _("İptal"), False),
                        ("reset", _("Kullanıcı Ayarını Sıfırla"), False),
                        ("root_del", _("Sistemden Sil (Root)"), True),
                    ],
                    on_response=_on_sys_choice,
                )
                return

        count = len(rows)
        heading = (
            _("Bu öğeyi silmek istediğinize emin misiniz?")
            if count == 1
            else _("Seçili {count} öğeyi silmek istediğinize emin misiniz?").format(count=count)
        )
        present_confirm_dialog(
            self,
            heading,
            ", ".join(r.app_data.name for r in rows[:5]),
            responses=[("no", _("İptal"), False), ("yes", _("Sil"), True)],
            on_response=lambda resp: self._delete_app_rows(rows, delete_sys=True) if resp == "yes" else None,
        )

    def _delete_app_rows(self, rows, delete_sys=True):
        sys_targets = []
        for r in rows:
            app = r.app_data
            user_path = os.path.join(AUTOSTART_DIR, app.filename)
            sys_path = os.path.join(SYS_AUTOSTART_DIR, app.filename)
            if os.path.exists(user_path):
                try:
                    os.remove(user_path)
                except OSError:
                    pass
            if delete_sys and app.is_sys and os.path.exists(sys_path):
                sys_targets.append(sys_path)
            cleanup_entry_artifacts(app.filename, cmd=app.cmd)

        if sys_targets:
            if shutil.which("pkexec"):
                res = subprocess.run(["pkexec", "rm", "-f", *sys_targets])
                if res.returncode != 0:
                    show_error_dialog(self, _("Çalıştırma Hatası!"), "pkexec rm failed.")
            else:
                show_error_dialog(self, _("Çalıştırma Hatası!"), "pkexec not found.")
        self.load_apps()
        self.refresh_status()

    # -----------------------------------------------------------------------
    # Live Process & Timer Status Refresh
    # -----------------------------------------------------------------------

    def refresh_status(self):
        try:
            res = subprocess.run(["ps", "-eo", "pid,ppid,%cpu,rss,args="], stdout=subprocess.PIPE, text=True, timeout=3)
            procs_by_pid, children_by_ppid = parse_ps_table(res.stdout)
        except Exception:
            procs_by_pid, children_by_ppid = {}, {}

        self_pid = str(os.getpid())
        for lb in (self.listbox_user, self.listbox_sys):
            for row in self._iter_listbox_rows(lb):
                pid = find_running_app_pid(
                    row.app_data.filename, row.app_data.cmd, procs_by_pid, self_pid=self_pid
                )
                if pid:
                    row.update_runtime_state(True, compute_tree_usage(pid, procs_by_pid, children_by_ppid))
                else:
                    row.update_runtime_state(False, "")

        self._update_app_action_sensitivity()

        if hasattr(self, "listbox_sched") and shutil.which("systemctl"):
            sched_rows = self._iter_listbox_rows(self.listbox_sched)
            if sched_rows:
                timer_map = self._query_timers_batch()
                for srow in sched_rows:
                    info = timer_map.get(f"{srow.task_data['id']}.timer")
                    srow.set_next_run(info["next_run"] if info else "-")

        return True

    # -----------------------------------------------------------------------
    # Logs Viewer Page
    # -----------------------------------------------------------------------

    def _refresh_log_sources(self, ensure_identifier=None):
        if not hasattr(self, "logs_dropdown"):
            return
        prev_id = ensure_identifier
        if prev_id is None:
            sel_idx = self.logs_dropdown.get_selected()
            if 0 <= sel_idx < len(self._log_items):
                prev_id = self._log_items[sel_idx][0]

        items = []
        for row in self._iter_listbox_rows(self.listbox_user):
            items.append((row.app_data.filename, f"🚀 {row.app_data.name}", False))
        for row in self._iter_listbox_rows(self.listbox_sys):
            log_file = os.path.join(CUSTOM_SCRIPTS_DIR, "logs", f"{row.app_data.filename}.log")
            if os.path.exists(log_file) or row.app_data.filename == ensure_identifier:
                items.append((row.app_data.filename, f"⚙️ {row.app_data.name}", False))
        if hasattr(self, "listbox_sched"):
            for srow in self._iter_listbox_rows(self.listbox_sched):
                items.append((srow.task_data["id"], f"⏰ {srow.task_data['name']}", True))

        self._log_items = items
        self.logs_model.splice(0, self.logs_model.get_n_items(), [label for (_id, label, _is_s) in items])

        if items:
            new_idx = 0
            if prev_id:
                for i, (iid, _lbl, _is_s) in enumerate(items):
                    if iid == prev_id:
                        new_idx = i
                        break
            self.logs_dropdown.set_selected(new_idx)
        self.refresh_selected_log()

    def open_logs_for(self, identifier, is_sched=False):
        self.stack.set_visible_child_name("page_logs")
        self._refresh_log_sources(ensure_identifier=(None if is_sched else identifier))
        for i, (iid, _lbl, item_sched) in enumerate(self._log_items):
            if iid == identifier and item_sched == is_sched:
                self.logs_dropdown.set_selected(i)
                break
        self.refresh_selected_log()

    def refresh_selected_log(self):
        if not hasattr(self, "log_text_view"):
            return
        idx = self.logs_dropdown.get_selected()
        if not self._log_items or idx >= len(self._log_items):
            self.log_text_view.get_buffer().set_text(_("Henüz kayıt bulunmuyor."))
            return
        ident, _lbl, is_sched = self._log_items[idx]
        txt = read_log_entries(ident, is_sched=is_sched)
        self.log_text_view.get_buffer().set_text(txt if txt else _("Henüz kayıt bulunmuyor."))

    def on_clear_selected_log(self, _btn):
        idx = self.logs_dropdown.get_selected()
        if not self._log_items or idx >= len(self._log_items):
            return
        ident, _lbl, _is_sched = self._log_items[idx]
        clear_log_file(ident)
        self.refresh_selected_log()
        self.show_toast(_("Kayıt temizlendi."))

    # -----------------------------------------------------------------------
    # Lingering & systemd --user Task Scheduler
    # -----------------------------------------------------------------------

    def check_linger_status(self):
        if not hasattr(self, "btn_linger"):
            return
        user = os.getenv("USER") or ""
        res = subprocess.run(["loginctl", "show-user", user, "--property=Linger"], stdout=subprocess.PIPE, text=True)
        is_linger = "Linger=yes" in (res.stdout or "")
        self.btn_linger.handler_block(self._linger_handler)
        self.btn_linger.set_active(is_linger)
        self.btn_linger.handler_unblock(self._linger_handler)

    def on_linger_toggled(self, widget, *_args):
        enable = widget.get_active()
        cmd = "enable-linger" if enable else "disable-linger"
        subprocess.run(["loginctl", cmd, os.getenv("USER") or ""])
        self.check_linger_status()

    def _query_timers_batch(self):
        if not os.path.isdir(SYSTEMD_USER_DIR):
            return {}
        unit_names = [
            os.path.basename(tf)
            for tf in sorted(glob.glob(os.path.join(SYSTEMD_USER_DIR, "gsam-*.timer")))
        ]
        if not unit_names:
            return {}
        try:
            res = subprocess.run(
                [
                    "systemctl", "--user", "show",
                    "--property=Id,ActiveState,UnitFileState,NextElapseUSecRealtime,NextElapseUSecMonotonic",
                    "--", *unit_names,
                ],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=3,
            )
            return parse_systemctl_show_timers(res.stdout)
        except Exception:
            return {}

    def _default_systemd_activator(self, task_id, t_type="", v1="", keep_enabled=True):
        if t_type == "calendar":
            ok, msg = validate_calendar_spec(v1)
            if not ok:
                return False, msg
        subprocess.run(
            [
                "systemctl", "--user", "import-environment",
                "DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY",
                "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS",
                "XDG_CURRENT_DESKTOP", "XDG_SESSION_TYPE",
            ],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        subprocess.run(["systemctl", "--user", "daemon-reload"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if keep_enabled:
            res = subprocess.run(
                ["systemctl", "--user", "enable", "--now", f"{task_id}.timer"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            if res.returncode != 0:
                return False, (res.stderr.strip() or _("Geçersiz zamanlayıcı ayarı."))
        return True, ""

    def apply_scheduled_task_transaction(self, task_id, name, cmd, t_type, v1, v2, is_terminal=False, keep_enabled=True, activator=None):
        """Write .service and .timer atomically; restore previous files on validation/activation failure."""
        os.makedirs(SYSTEMD_USER_DIR, exist_ok=True)
        sf = os.path.join(SYSTEMD_USER_DIR, f"{task_id}.service")
        tf = os.path.join(SYSTEMD_USER_DIR, f"{task_id}.timer")

        orig_sf = None
        orig_tf = None
        if os.path.exists(sf):
            with open(sf, "r", encoding="utf-8", errors="ignore") as f:
                orig_sf = f.read()
        if os.path.exists(tf):
            with open(tf, "r", encoding="utf-8", errors="ignore") as f:
                orig_tf = f.read()

        self._write_systemd_files(task_id, name, cmd, t_type, v1, v2, is_terminal=is_terminal)

        if activator is not None:
            ok, err_msg = activator(task_id)
        else:
            ok, err_msg = self._default_systemd_activator(task_id, t_type=t_type, v1=v1, keep_enabled=keep_enabled)

        if not ok:
            if orig_sf is not None:
                with open(sf, "w", encoding="utf-8") as f:
                    f.write(orig_sf)
            elif os.path.exists(sf):
                os.remove(sf)

            if orig_tf is not None:
                with open(tf, "w", encoding="utf-8") as f:
                    f.write(orig_tf)
            elif os.path.exists(tf):
                os.remove(tf)

            if activator is None and shutil.which("systemctl"):
                subprocess.run(["systemctl", "--user", "daemon-reload"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return False, err_msg

        return True, ""

    def _write_systemd_files(self, task_id, name, cmd, t_type, v1, v2, is_terminal=False):
        os.makedirs(SYSTEMD_USER_DIR, exist_ok=True)
        os.makedirs(os.path.join(CUSTOM_SCRIPTS_DIR, "pids"), exist_ok=True)
        os.makedirs(os.path.join(CUSTOM_SCRIPTS_DIR, "logs"), exist_ok=True)

        runner_path = os.path.join(CUSTOM_SCRIPTS_DIR, "runner.py")
        pid_file = os.path.join(CUSTOM_SCRIPTS_DIR, "pids", f"{task_id}.pid")
        log_file = os.path.join(CUSTOM_SCRIPTS_DIR, "logs", f"{task_id}.log")

        raw_cmd = cmd
        if is_terminal:
            term = detect_terminal_emulator()
            if term == "gnome-terminal":
                run_cmd = f"gnome-terminal --wait -- bash -c {shlex.quote(raw_cmd)}"
            elif term in ("ptyxis", "kgx"):
                run_cmd = f"{term} -- bash -c {shlex.quote(raw_cmd)}"
            elif term in ("konsole", "kitty", "alacritty", "xterm"):
                run_cmd = f"{term} -e bash -c {shlex.quote(raw_cmd)}"
            else:
                run_cmd = f"{term} -e {shlex.quote(f'bash -c {shlex.quote(raw_cmd)}')}"
        else:
            run_cmd = raw_cmd

        term_flag = "1" if is_terminal else "0"
        exec_start = (
            f"python3 {shlex.quote(runner_path)} {shlex.quote(pid_file)} "
            f"{shlex.quote(run_cmd)} {shlex.quote(log_file)} {term_flag}"
        )

        clean_name = name.replace("\n", " ").strip()
        esc_name = escape_systemd_specifiers(clean_name)
        esc_exec = escape_systemd_specifiers(exec_start)

        srv = (
            f"# X-GSAM-Name={encode_desktop_value(clean_name)}\n"
            f"# X-GSAM-Cmd={encode_desktop_value(raw_cmd)}\n"
            f"# X-GSAM-Terminal={'true' if is_terminal else 'false'}\n"
            "[Unit]\n"
            f"Description=GSAM Görev: {esc_name}\n\n"
            "[Service]\n"
            "Type=oneshot\n"
            f"ExecStart={esc_exec}\n"
        )
        with open(os.path.join(SYSTEMD_USER_DIR, f"{task_id}.service"), "w", encoding="utf-8") as f:
            f.write(srv)

        tmr = (
            "[Unit]\n"
            f"Description=Timer: {esc_name}\n\n"
            "[Timer]\n"
            "Persistent=true\n"
        )
        if t_type == "interval":
            tmr += f"OnActiveSec={v1}{v2}\nOnUnitActiveSec={v1}{v2}\n"
        elif t_type == "calendar":
            tmr += f"OnCalendar={v1}\n"
        elif t_type == "boot":
            tmr += f"OnBootSec={v1}s\n"
        elif t_type == "login":
            tmr += f"OnStartupSec={v1}s\n"
        tmr += "[Install]\nWantedBy=timers.target\n"

        with open(os.path.join(SYSTEMD_USER_DIR, f"{task_id}.timer"), "w", encoding="utf-8") as f:
            f.write(tmr)

    def _parse_systemd_task_files(self, task_id, tf, sf):
        if not os.path.exists(tf) or not os.path.exists(sf):
            return None

        c = configparser.ConfigParser(strict=False, interpolation=None)
        try:
            c.read(tf, encoding="utf-8")
        except Exception:
            pass

        s = configparser.ConfigParser(strict=False, interpolation=None)
        try:
            s.read(sf, encoding="utf-8")
        except Exception:
            pass

        meta_name = None
        meta_cmd = None
        meta_term = None
        raw_exec_cmd = ""
        try:
            with open(sf, "r", encoding="utf-8", errors="ignore") as s_file:
                for raw_line in s_file:
                    line = raw_line.strip()
                    if line.startswith("# X-GSAM-Name="):
                        meta_name = decode_desktop_value(line.split("=", 1)[1])
                    elif line.startswith("# X-GSAM-Cmd="):
                        meta_cmd = decode_desktop_value(line.split("=", 1)[1])
                    elif line.startswith("# X-GSAM-Terminal="):
                        meta_term = (line.split("=", 1)[1].strip().lower() == "true")
                    elif line.startswith("ExecStart="):
                        cmd_full = unescape_systemd_specifiers(line.split("=", 1)[1].strip())
                        try:
                            parts = shlex.split(cmd_full)
                            if len(parts) >= 4:
                                raw_exec_cmd = parts[3]
                        except ValueError:
                            pass
        except OSError:
            return None

        if meta_name is not None:
            name = meta_name
        else:
            desc = unescape_systemd_specifiers(s.get("Unit", "Description", fallback=task_id))
            name = desc.replace("GSAM Görev: ", "", 1)

        if meta_cmd is not None:
            cmd = meta_cmd
            is_terminal = bool(meta_term)
        else:
            cmd = raw_exec_cmd
            is_terminal = False
            if cmd.startswith("gnome-terminal -- "):
                cmd = cmd.replace("gnome-terminal -- ", "", 1)
                is_terminal = True

        t_type, v1, v2, t_desc = "", "", "", _("Bilinmiyor")
        if c.has_option("Timer", "OnUnitActiveSec"):
            t_type = "interval"
            v = c.get("Timer", "OnUnitActiveSec")
            v1 = "".join(filter(str.isdigit, v)) or "1"
            v2 = "".join(filter(str.isalpha, v)) or "min"
            unit_labels = {
                "s": _("Saniye"), "min": _("Dakika"), "h": _("Saat"),
                "d": _("Gün"), "w": _("Hafta"), "M": _("Ay"), "y": _("Yıl"),
            }
            t_desc = f"{_('Her')} {v1} {unit_labels.get(v2, v2)}"
        elif c.has_option("Timer", "OnCalendar"):
            t_type = "calendar"
            v1 = unescape_systemd_specifiers(c.get("Timer", "OnCalendar"))
            t_desc = f"{_('Takvim:')} {v1}"
        elif c.has_option("Timer", "OnBootSec"):
            t_type = "boot"
            v1 = c.get("Timer", "OnBootSec").replace("s", "").strip()
            t_desc = f"{_('Sistem Açılışında (Boot)')} ({v1}s)"
        elif c.has_option("Timer", "OnStartupSec"):
            t_type = "login"
            v1 = c.get("Timer", "OnStartupSec").replace("s", "").strip()
            t_desc = f"{_('Oturum Açılışında (Login)')} ({v1}s)"

        return {
            "id": task_id,
            "name": name,
            "cmd": cmd,
            "is_terminal": is_terminal,
            "type": t_type,
            "val1": v1,
            "val2": v2,
            "trigger_desc": t_desc,
        }

    def load_sched_tasks(self):
        if not hasattr(self, "listbox_sched"):
            return
        self._clear_listbox(self.listbox_sched)
        if not os.path.exists(SYSTEMD_USER_DIR):
            return

        timer_map = self._query_timers_batch()
        tasks = []
        for tf in sorted(glob.glob(os.path.join(SYSTEMD_USER_DIR, "gsam-*.timer"))):
            t_id = os.path.basename(tf).replace(".timer", "")
            sf = os.path.join(SYSTEMD_USER_DIR, f"{t_id}.service")
            parsed = self._parse_systemd_task_files(t_id, tf, sf)
            if not parsed:
                continue
            tinfo = timer_map.get(f"{t_id}.timer", {})
            parsed["enabled"] = bool(tinfo.get("enabled", False))
            parsed["next_run"] = tinfo.get("next_run", "-")
            tasks.append(parsed)

        tasks.sort(key=lambda t: t["name"].lower())
        for task in tasks:
            self.listbox_sched.append(
                ScheduledTaskRow(
                    task,
                    on_toggle=self._on_sched_row_toggled,
                    on_edit=lambda r: self._open_sched_edit(r.task_data),
                    on_context_menu=self._on_sched_context_menu,
                )
            )
        self.on_sched_selection_changed(self.listbox_sched)
        self._refresh_log_sources()

    def on_sched_selection_changed(self, listbox):
        rows = listbox.get_selected_rows()
        has_sel = len(rows) > 0
        self.btn_sched_run.set_sensitive(has_sel)
        self.btn_sched_logs.set_sensitive(len(rows) == 1)
        self.btn_sched_edit.set_sensitive(len(rows) == 1)
        self.btn_sched_rem.set_sensitive(has_sel)

    def _on_sched_row_toggled(self, row: ScheduledTaskRow, active: bool):
        t_id = row.task_data["id"]
        row.task_data["enabled"] = active
        action = "enable" if active else "disable"
        subprocess.run(["systemctl", "--user", action, "--now", f"{t_id}.timer"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run(["systemctl", "--user", "daemon-reload"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.refresh_status()

    def _on_sched_context_menu(self, row: ScheduledTaskRow, x, y):
        if row not in self.listbox_sched.get_selected_rows():
            self.listbox_sched.unselect_all()
            self.listbox_sched.select_row(row)
        srows = self.listbox_sched.get_selected_rows()
        self._popup_context_menu(
            row, x, y,
            [
                ("media-playback-start-symbolic", _("Şimdi Çalıştır"), lambda: self.on_sched_run(None), True),
                ("text-x-generic-symbolic", _("Kayıtları Gör"), lambda: self.open_logs_for(row.task_data["id"], is_sched=True), len(srows) == 1),
                ("document-edit-symbolic", _("Düzenle"), lambda: self.on_sched_edit(None), len(srows) == 1),
                ("user-trash-symbolic", _("Sil"), lambda: self.on_sched_rem(None), True),
                None,
                ("folder-open-symbolic", _("Dosya Konumunu Aç"), lambda: open_folder_native(SYSTEMD_USER_DIR), len(srows) == 1),
            ],
        )

    def on_sched_run(self, _widget):
        for row in self.listbox_sched.get_selected_rows():
            t_id = row.task_data["id"]
            subprocess.Popen(["systemctl", "--user", "start", f"{t_id}.service"])
        self.show_toast(_("Görev başlatıldı."))

    def on_sched_view_logs(self, _widget):
        rows = self.listbox_sched.get_selected_rows()
        if rows:
            self.open_logs_for(rows[0].task_data["id"], is_sched=True)

    def on_sched_add(self, _widget):
        def _save(data):
            task_id = "gsam-" + str(uuid.uuid4())[:8]
            cmd = self.save_custom_script(f"{task_id}.desktop", data["cmd"]) if data["is_code"] else data["cmd"]
            ok, err = self.apply_scheduled_task_transaction(
                task_id, data["name"], cmd, data["type"], data["v1"], data["v2"],
                is_terminal=data["is_terminal"], keep_enabled=True,
            )
            if not ok:
                show_error_dialog(self, _("Görev Başlatılamadı"), err or _("Geçersiz zamanlayıcı ayarı."))
                return False
            self.load_sched_tasks()
            return True

        dlg = ScheduleDialog(self, _("Yeni Görev"), on_save=_save)
        dlg.present()

    def on_sched_edit(self, _widget):
        rows = self.listbox_sched.get_selected_rows()
        if len(rows) == 1:
            self._open_sched_edit(rows[0].task_data)

    def _open_sched_edit(self, tdata: dict):
        ui_task = {
            "id": tdata["id"],
            "name": tdata["name"],
            "cmd": tdata["cmd"],
            "is_terminal": tdata.get("is_terminal", False),
            "type": tdata["type"],
            "val_int": int(tdata["val1"]) if tdata["type"] == "interval" and str(tdata["val1"]).isdigit() else 1,
            "val_unit": tdata["val2"] or "min",
            "val_cal": tdata["val1"] if tdata["type"] == "calendar" else "",
            "val_delay": int(tdata["val1"]) if tdata["type"] in ("boot", "login") and str(tdata["val1"]).isdigit() else 0,
        }

        def _save(data):
            task_id = tdata["id"]
            cmd = self.save_custom_script(f"{task_id}.desktop", data["cmd"]) if data["is_code"] else data["cmd"]
            ok, err = self.apply_scheduled_task_transaction(
                task_id, data["name"], cmd, data["type"], data["v1"], data["v2"],
                is_terminal=data["is_terminal"], keep_enabled=tdata.get("enabled", True),
            )
            if not ok:
                show_error_dialog(self, _("Görev Başlatılamadı"), err or _("Geçersiz zamanlayıcı ayarı."))
                return False
            self.load_sched_tasks()
            return True

        dlg = ScheduleDialog(self, _("Görevi Düzenle"), task=ui_task, on_save=_save)
        dlg.present()

    def on_sched_rem(self, _widget):
        rows = self.listbox_sched.get_selected_rows()
        if not rows:
            return

        def _do_del(resp):
            if resp != "yes":
                return
            for r in rows:
                t_id = r.task_data["id"]
                subprocess.run(["systemctl", "--user", "disable", "--now", f"{t_id}.timer"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                for ext in (".service", ".timer"):
                    fp = os.path.join(SYSTEMD_USER_DIR, f"{t_id}{ext}")
                    if os.path.exists(fp):
                        try:
                            os.remove(fp)
                        except OSError:
                            pass
                cleanup_entry_artifacts(t_id, cmd=r.task_data.get("cmd", ""))
            subprocess.run(["systemctl", "--user", "daemon-reload"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.load_sched_tasks()

        present_confirm_dialog(
            self,
            _("Seçili görevleri silmek istiyor musunuz?"),
            ", ".join(r.task_data["name"] for r in rows[:5]),
            responses=[("no", _("İptal"), False), ("yes", _("Sil"), True)],
            on_response=_do_del,
        )


class GSAMApplication(_BaseApplication):
    def __init__(self):
        super().__init__(
            application_id=APP_ID,
            flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE,
        )
        GLib.set_prgname("baslangic-yoneticisi")
        self.win = None
        self._start_in_tray = False

    def do_command_line(self, command_line):
        args = command_line.get_arguments()[1:]
        want_tray = ("--tray" in args)
        if self.win is None:
            self._start_in_tray = want_tray
            self.activate()
        else:
            if not want_tray:
                self.win.restore_from_tray()
        return 0

    def do_activate(self):
        if self.win is None:
            self.win = AutostartManager(application=self, start_in_tray=self._start_in_tray)
            if self._start_in_tray and self.win.tray_available and self.win._ensure_tray_helper():
                self.win._send_tray_cmd({"op": "status", "active": True})
                self.win.set_visible(False)
            else:
                self.win.present()
        else:
            self.win.restore_from_tray()


if __name__ == "__main__":
    app = GSAMApplication()
    sys.exit(app.run(sys.argv))
