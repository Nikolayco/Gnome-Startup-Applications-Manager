#!/usr/bin/env python3
import datetime
import gettext
import glob
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys

AUTOSTART_DIR = os.path.expanduser("~/.config/autostart")
SYS_AUTOSTART_DIR = "/etc/xdg/autostart"
DATA_DIR = os.path.expanduser("~/.local/share/Gnome-Startup-Applications-Manager")
CUSTOM_SCRIPTS_DIR = os.path.join(DATA_DIR, "scripts")
PRESERVED_SCRIPTS_DIR = os.path.expanduser("~/.local/share/autostart-scripts")
APP_ICON = "system-run"
SYSTEMD_USER_DIR = os.path.expanduser("~/.config/systemd/user")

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

        # Relocate inline custom scripts so removing scripts_dir doesn't break them
        cmd_stripped = gsam_cmd.strip().strip('"').strip("'")
        if os.path.abspath(cmd_stripped).startswith(scripts_dir + os.sep) and os.path.isfile(cmd_stripped):
            base = os.path.basename(cmd_stripped)
            if base not in ("runner.py", "minimize_wrapper.sh"):
                os.makedirs(preserved_scripts_dir, exist_ok=True)
                dest = os.path.join(preserved_scripts_dir, base)
                shutil.copy2(cmd_stripped, dest)
                os.chmod(dest, 0o755)
                gsam_cmd = shlex.quote(dest) if " " in dest else dest

        # Desktop Exec= cannot contain literal newlines; wrap multiline commands via bash -c
        if "\n" in gsam_cmd:
            exec_val = f"bash -c {shlex.quote(gsam_cmd)}"
        else:
            exec_val = gsam_cmd

        new_lines = []
        wrote_exec = False
        wrote_term = False
        in_desktop_entry = False
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("[") and stripped.endswith("]"):
                in_desktop_entry = (stripped == "[Desktop Entry]")
            if in_desktop_entry:
                if stripped.startswith(("X-GSAM-Cmd=", "X-GSAM-Terminal=", "X-GSAM-TermSize=")):
                    continue
                if stripped.startswith("Exec="):
                    new_lines.append(f"Exec={exec_val}\n")
                    wrote_exec = True
                    continue
                if stripped.lower().startswith("terminal="):
                    new_lines.append(f"Terminal={'true' if gsam_term else 'false'}\n")
                    wrote_term = True
                    continue
            new_lines.append(line)

        if not wrote_exec:
            new_lines.append(f"Exec={exec_val}\n")
        if not wrote_term:
            new_lines.append(f"Terminal={'true' if gsam_term else 'false'}\n")

        try:
            with open(path, "w", encoding="utf-8") as f:
                f.writelines(new_lines)
            unwrapped += 1
        except OSError:
            continue

    return unwrapped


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
    return None


if __name__ == "__main__":
    _cli_rc = _handle_pre_gui_cli(sys.argv[1:])
    if _cli_rc is not None:
        sys.exit(_cli_rc)

import gi
gi.require_version('Gtk', '3.0')
from gi.repository import Gtk, GLib, Gio, GdkPixbuf, Gdk

try:
    gi.require_version('AyatanaAppIndicator3', '0.1')
    from gi.repository import AyatanaAppIndicator3 as AppIndicator3
except ValueError:
    try:
        gi.require_version('AppIndicator3', '0.1')
        from gi.repository import AppIndicator3
    except ValueError:
        AppIndicator3 = None



MINIMIZE_WRAPPER_SH_SOURCE = """#!/bin/bash
TITLE="$1"
shift
if [ "${XDG_SESSION_TYPE:-}" != "wayland" ] && [ -n "${DISPLAY:-}" ] && command -v xdotool >/dev/null 2>&1; then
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

# Written to CUSTOM_SCRIPTS_DIR/runner.py and executed as a subprocess. It
# tracks the launched command's PID (for Start/Stop and recursive CPU/RAM) and
# writes bounded, timestamped start/exit logs without breaking interactive TTYs.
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
    clean_cmd = re.sub(r"%[fFuUdDnNickvm]", "", cmd).strip()
    if not clean_cmd:
        return "", None
    try:
        tokens = shlex.split(clean_cmd)
    except ValueError:
        tokens = clean_cmd.split()
    tokens = _strip_env_tokens(tokens)
    if not tokens:
        return "", None

    first_base = os.path.basename(tokens[0])
    if first_base in ("gnome-terminal", "ptyxis", "kgx") and "--" in tokens:
        sep = tokens.index("--")
        tokens = _strip_env_tokens(tokens[sep + 1:])
    elif first_base in ("x-terminal-emulator", "xfce4-terminal", "xterm") and "-e" in tokens:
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
        for i, arg in enumerate(tokens[1:], start=1):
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

    if os.path.exists(pid_file):
        try:
            with open(pid_file, "r", encoding="utf-8") as f:
                pid_str = f.read().strip()
            if pid_str.isdigit():
                os.kill(int(pid_str), signal.SIGTERM)
                return True
        except ProcessLookupError:
            try:
                os.remove(pid_file)
            except OSError:
                pass
        except OSError:
            pass

    if procs_by_pid is None:
        try:
            res = subprocess.run(["ps", "-eo", "pid,ppid,%cpu,rss,args="], stdout=subprocess.PIPE, text=True, timeout=3)
            procs_by_pid, _ = parse_ps_table(res.stdout)
        except Exception:
            procs_by_pid = {}

    matched_pid = find_running_app_pid(filename, cmd, procs_by_pid, scripts_dir=scripts_dir)
    if matched_pid and matched_pid.isdigit():
        try:
            os.kill(int(matched_pid), signal.SIGTERM)
            return True
        except OSError:
            return False
    return False


_VALID_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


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
                # Strip trailing timezone token if verbose, keep readable date/time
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

class CmdTextView(Gtk.ScrolledWindow):
    def __init__(self):
        super().__init__()
        self.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.set_size_request(-1, 70)
        self.tv = Gtk.TextView()
        self.tv.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.tv.set_monospace(True)
        self.tv.set_hexpand(True)
        self.add(self.tv)
        self.show_all()
        
    def get_text(self):
        buf = self.tv.get_buffer()
        return buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True).strip()
        
    def set_text(self, text):
        self.tv.get_buffer().set_text(text)


class CommandSourceEditor:
    """Shared 'what should run' picker: an existing file/command, a small
    inline script, or an already-installed application. Used by both
    AppDialog (startup items) and ScheduleDialog (scheduled tasks) so both
    offer the same three ways to choose a command.

    `entry_name` is auto-filled when empty (from a browsed file or a picked
    app); `terminal_toggle` is any widget with get_active()/set_active()
    (Gtk.CheckButton or Gtk.Switch both qualify) that gets turned on for
    .sh/.py files or apps that need a terminal. `entry_comment` and
    `on_icon_picked` are optional since scheduled tasks have no comment or
    icon concept.
    """

    def __init__(self, parent_window, entry_name, terminal_toggle, entry_comment=None, on_icon_picked=None):
        self.parent_window = parent_window
        self.entry_name = entry_name
        self.terminal_toggle = terminal_toggle
        self.entry_comment = entry_comment
        self.on_icon_picked = on_icon_picked

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.SLIDE_LEFT_RIGHT)

        file_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        self.entry_cmd = CmdTextView()
        file_box.pack_start(self.entry_cmd, True, True, 0)
        btn_browse = Gtk.Button()
        btn_browse.add(Gtk.Image.new_from_icon_name("folder-open-symbolic", Gtk.IconSize.BUTTON))
        btn_browse.connect("clicked", self.on_browse_clicked)
        file_box.pack_start(btn_browse, False, False, 0)

        self.text_buffer = Gtk.TextBuffer()
        self.text_view = Gtk.TextView(buffer=self.text_buffer)
        self.text_view.set_wrap_mode(Gtk.WrapMode.WORD)
        self.text_view.set_monospace(True)
        scroll_tv = Gtk.ScrolledWindow()
        scroll_tv.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll_tv.set_size_request(-1, 100)
        scroll_tv.add(self.text_view)

        self.stack.add_titled(file_box, "file", _("Mevcut Dosya / Komut Seç"))
        self.stack.add_titled(scroll_tv, "code", _("Mini Editör (Kodu Buraya Yaz)"))
        self.stack.add_titled(self._build_installed_apps_page(), "installed", _("Kurulu Uygulamalar"))

        switcher = Gtk.StackSwitcher()
        switcher.set_stack(self.stack)
        switcher.set_halign(Gtk.Align.START)

        self.widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        self.widget.pack_start(switcher, False, False, 0)
        self.widget.pack_start(self.stack, True, True, 0)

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
        self.installed_store = Gtk.ListStore(str, str, str, str, bool)  # icon, name, comment, exec, terminal

        self.installed_search = Gtk.SearchEntry()
        self.installed_search.set_placeholder_text(_("Uygulama Ara..."))
        self.installed_search.connect("search-changed", lambda w: self.installed_filter.refilter())

        self.installed_filter = self.installed_store.filter_new()
        self.installed_filter.set_visible_func(self._filter_installed_apps)

        self.installed_tree = Gtk.TreeView(model=self.installed_filter)
        self.installed_tree.set_headers_visible(False)
        self.installed_tree.connect("row-activated", lambda tv, path, col: self._apply_installed_selection())

        col = Gtk.TreeViewColumn(_("Uygulama Adı"))
        render_icon = Gtk.CellRendererPixbuf()
        render_icon.set_property("stock-size", Gtk.IconSize.DND)
        col.pack_start(render_icon, False)
        col.add_attribute(render_icon, "icon-name", 0)
        render_text = Gtk.CellRendererText()
        render_text.set_property("ellipsize", 3)
        col.pack_start(render_text, True)
        col.set_cell_data_func(render_text, self._render_installed_app_text)
        self.installed_tree.append_column(col)

        self._populate_installed_apps()

        scroll_installed = Gtk.ScrolledWindow()
        scroll_installed.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll_installed.set_size_request(-1, 100)
        scroll_installed.add(self.installed_tree)

        btn_use_installed = Gtk.Button(label=_("Seçileni Kullan"))
        btn_use_installed.connect("clicked", lambda w: self._apply_installed_selection())

        vbox_installed = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        vbox_installed.pack_start(self.installed_search, False, False, 0)
        vbox_installed.pack_start(scroll_installed, True, True, 0)
        vbox_installed.pack_start(btn_use_installed, False, False, 0)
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
                    icon_names = icon_obj.get_names()
                    if icon_names:
                        icon_name = icon_names[0]

                comment = app_info.get_description() or ""
                terminal = bool(app_info.get_boolean("Terminal")) if isinstance(app_info, Gio.DesktopAppInfo) else False

                entries.append((icon_name, name, comment, exec_cmd, terminal))
            except Exception:
                continue

        entries.sort(key=lambda e: e[1].lower())
        for entry in entries:
            self.installed_store.append(list(entry))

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

    def _filter_installed_apps(self, model, treeiter, data):
        query = self.installed_search.get_text().strip().lower()
        if not query:
            return True
        name = (model[treeiter][1] or "").lower()
        comment = (model[treeiter][2] or "").lower()
        return query in name or query in comment

    def _render_installed_app_text(self, col, cell, model, treeiter, data):
        name = GLib.markup_escape_text(model[treeiter][1] or "")
        comment = model[treeiter][2]
        if comment:
            comment = GLib.markup_escape_text(comment)
            cell.set_property("markup", f"<b>{name}</b>\n<span size='small' foreground='#888888'>{comment}</span>")
        else:
            cell.set_property("markup", f"<b>{name}</b>")

    def _apply_installed_selection(self):
        selection = self.installed_tree.get_selection()
        model, treeiter = selection.get_selected()
        if treeiter is None:
            return
        icon_name = model[treeiter][0]
        name = model[treeiter][1]
        comment = model[treeiter][2]
        exec_cmd = model[treeiter][3]
        terminal = model[treeiter][4]
        self.entry_name.set_text(name)
        if self.entry_comment is not None:
            self.entry_comment.set_text(comment)
        self.entry_cmd.set_text(exec_cmd)
        self.terminal_toggle.set_active(terminal)
        if self.on_icon_picked:
            self.on_icon_picked(icon_name)
        self.stack.set_visible_child_name("file")

    def on_browse_clicked(self, widget):
        dialog = Gtk.FileChooserDialog(title=_("Çalıştırılacak Dosyayı Seçin"), parent=self.parent_window, action=Gtk.FileChooserAction.OPEN)
        dialog.add_buttons(_("İptal"), Gtk.ResponseType.CANCEL, _("Seç"), Gtk.ResponseType.OK)
        filter_all = Gtk.FileFilter()
        filter_all.set_name(_("Tüm Dosyalar"))
        filter_all.add_pattern("*")
        dialog.add_filter(filter_all)
        response = dialog.run()
        if response == Gtk.ResponseType.OK:
            filepath = dialog.get_filename()
            self.entry_cmd.set_text(f'"{filepath}"' if " " in filepath else filepath)
            if not self.entry_name.get_text().strip():
                name_no_ext = os.path.splitext(os.path.basename(filepath))[0]
                self.entry_name.set_text(name_no_ext.replace("-", " ").replace("_", " ").title())
            if filepath.endswith(".sh") or filepath.endswith(".py"):
                self.terminal_toggle.set_active(True)
        dialog.destroy()


class AppDialog(Gtk.Dialog):
    def __init__(self, parent, title, app=None):
        super().__init__(title=title, transient_for=parent, flags=Gtk.DialogFlags.MODAL | Gtk.DialogFlags.DESTROY_WITH_PARENT)
        self.set_default_size(580, 420)
        self.original_icon = app.icon if app else "application-x-executable"

        
        self.add_buttons(_("İptal"), Gtk.ResponseType.CANCEL, _("Kaydet"), Gtk.ResponseType.OK)
        save_btn = self.get_widget_for_response(Gtk.ResponseType.OK)
        save_btn.get_style_context().add_class("suggested-action")
        
        box = self.get_content_area()
        box.set_spacing(15)
        box.set_margin_top(20)
        box.set_margin_bottom(20)
        box.set_margin_start(20)
        box.set_margin_end(20)
        
        grid = Gtk.Grid()
        grid.set_row_spacing(15)
        grid.set_column_spacing(15)
        box.pack_start(grid, True, True, 0)
        
        lbl_name = Gtk.Label(label=_("Uygulama Adı:"), xalign=0)
        lbl_name.get_style_context().add_class("dim-label")
        grid.attach(lbl_name, 0, 0, 1, 1)
        self.entry_name = Gtk.Entry(placeholder_text=_("Örn: Yedekleme"))
        self.entry_name.set_hexpand(True)
        grid.attach(self.entry_name, 1, 0, 1, 1)
        
        lbl_comment = Gtk.Label(label=_("Açıklama (İsteğe):"), xalign=0)
        lbl_comment.get_style_context().add_class("dim-label")
        grid.attach(lbl_comment, 0, 1, 1, 1)
        self.entry_comment = Gtk.Entry(placeholder_text=_("Kısaca açıklama yazın..."))
        grid.attach(self.entry_comment, 1, 1, 1, 1)

        lbl_delay = Gtk.Label(label=_("Gecikme (Sn):"), xalign=0)
        lbl_delay.get_style_context().add_class("dim-label")
        grid.attach(lbl_delay, 0, 2, 1, 1)
        
        self.spin_delay = Gtk.SpinButton.new_with_range(0, 300, 1)
        self.spin_delay.set_tooltip_text(_("Sistem açıldıktan kaç saniye sonra çalışsın?"))
        grid.attach(self.spin_delay, 1, 2, 1, 1)

        lbl_term = Gtk.Label(label=_("Pencere Modu:"), xalign=0)
        lbl_term.get_style_context().add_class("dim-label")
        grid.attach(lbl_term, 0, 3, 1, 1)

        term_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=15)
        self.check_terminal = Gtk.CheckButton(label=_("Terminalde çalıştır"))
        term_box.pack_start(self.check_terminal, False, False, 0)
        
        self.combo_term_size = Gtk.ComboBoxText()
        self.combo_term_size.append("maximize", "Maximize")
        self.combo_term_size.append("normal", "Normal")
        self.combo_term_size.append("minimize", "Minimize")
        self.combo_term_size.set_active_id("normal")
        self.combo_term_size.set_sensitive(False)
        self.check_terminal.connect("toggled", lambda w: self.combo_term_size.set_sensitive(w.get_active()))
        
        term_box.pack_start(self.combo_term_size, False, False, 0)
        grid.attach(term_box, 1, 3, 1, 1)

        lbl_source = Gtk.Label(label=_("Çalışacak Dosya/Kod:"), xalign=0)
        lbl_source.get_style_context().add_class("dim-label")
        grid.attach(lbl_source, 0, 4, 1, 1)

        self.cmd_source = CommandSourceEditor(
            self, self.entry_name, self.check_terminal,
            entry_comment=self.entry_comment,
            on_icon_picked=lambda icon: setattr(self, "original_icon", icon),
        )
        grid.attach(self.cmd_source.widget, 1, 4, 1, 1)

        if app:
            self.entry_name.set_text(app.name)
            self.entry_comment.set_text(app.comment)
            self.check_terminal.set_active(app.terminal)
            self.combo_term_size.set_active_id(app.term_size)
            self.combo_term_size.set_sensitive(app.terminal)
            self.spin_delay.set_value(app.delay)

            if app.cmd.startswith(CUSTOM_SCRIPTS_DIR):
                try:
                    with open(app.cmd, 'r') as f:
                        lines = f.readlines()
                        if lines and lines[0].startswith("#!"):
                            content = "".join(lines[1:])
                        else:
                            content = "".join(lines)
                        self.cmd_source.show_code(content.strip())
                except: pass
            else:
                self.cmd_source.set_command_text(app.cmd)

        self.show_all()


class ScheduleDialog(Gtk.Dialog):
    def __init__(self, parent, title, task=None):
        super().__init__(title=title, transient_for=parent, flags=Gtk.DialogFlags.MODAL | Gtk.DialogFlags.DESTROY_WITH_PARENT)
        self.set_default_size(600, 620)
        self.add_buttons(_("İptal"), Gtk.ResponseType.CANCEL, _("Kaydet"), Gtk.ResponseType.OK)
        self.get_widget_for_response(Gtk.ResponseType.OK).get_style_context().add_class("suggested-action")

        box = self.get_content_area()
        box.set_spacing(15)
        box.set_margin_top(20)
        box.set_margin_bottom(20)
        box.set_margin_start(20)
        box.set_margin_end(20)

        grid = Gtk.Grid()
        grid.set_row_spacing(15)
        grid.set_column_spacing(15)
        box.pack_start(grid, True, True, 0)

        # Name
        lbl_name = Gtk.Label(label=_("Görev Adı:"), xalign=0)
        grid.attach(lbl_name, 0, 0, 1, 1)
        self.entry_name = Gtk.Entry(placeholder_text=_("Örn: Otomatik Yedekleme"))
        self.entry_name.set_hexpand(True)
        grid.attach(self.entry_name, 1, 0, 1, 1)
        
        # Terminal Switch (built before the command picker below, which needs it)
        self.switch_term = Gtk.Switch()
        self.switch_term.set_halign(Gtk.Align.START)
        self.switch_term.set_valign(Gtk.Align.CENTER)

        # Command
        lbl_cmd = Gtk.Label(label=_("Komut / Dosya:"), xalign=0)
        grid.attach(lbl_cmd, 0, 1, 1, 1)
        self.cmd_source = CommandSourceEditor(self, self.entry_name, self.switch_term)
        grid.attach(self.cmd_source.widget, 1, 1, 1, 1)

        # Terminal Switch
        lbl_term = Gtk.Label(label=_("Terminalde Çalıştır:"), xalign=0)
        grid.attach(lbl_term, 0, 2, 1, 1)
        grid.attach(self.switch_term, 1, 2, 1, 1)

        # Trigger Type
        lbl_type = Gtk.Label(label=_("Tetikleyici:"), xalign=0)
        grid.attach(lbl_type, 0, 3, 1, 1)
        self.combo_type = Gtk.ComboBoxText()
        self.combo_type.append("interval", _("Belirli Aralıklarla (Tekrarla)"))
        self.combo_type.append("calendar", _("Belirli Gün/Saat (Takvim)"))
        self.combo_type.append("boot", _("Sistem Açılışında (Boot)"))
        self.combo_type.append("login", _("Oturum Açılışında (Login)"))
        self.combo_type.set_active_id("interval")
        grid.attach(self.combo_type, 1, 3, 1, 1)
        
        # Trigger Settings Stack
        self.stack = Gtk.Stack()
        
        # Interval Box
        box_int = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        self.spin_int = Gtk.SpinButton.new_with_range(1, 1000, 1)
        self.combo_int_unit = Gtk.ComboBoxText()
        self.combo_int_unit.append("s", _("Saniye"))
        self.combo_int_unit.append("min", _("Dakika"))
        self.combo_int_unit.append("h", _("Saat"))
        self.combo_int_unit.append("d", _("Gün"))
        self.combo_int_unit.append("w", _("Hafta"))
        self.combo_int_unit.append("M", _("Ay"))
        self.combo_int_unit.append("y", _("Yıl"))
        self.combo_int_unit.set_active_id("min")
        box_int.pack_start(self.spin_int, False, False, 0)
        box_int.pack_start(self.combo_int_unit, False, False, 0)
        self.stack.add_named(box_int, "interval")
        
        # Calendar Box (Modern UI)
        box_cal = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        self.stack_cal_ui = Gtk.Stack()
        box_cal.pack_start(self.stack_cal_ui, True, True, 0)
        
        box_easy = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        self.chk_everyday = Gtk.CheckButton(label=_("Her Gün"))
        self.chk_everyday.set_active(True)
        box_easy.pack_start(self.chk_everyday, False, False, 0)
        
        self.cal_date_btn = Gtk.MenuButton(label=_("Tarih Seç"))
        self.cal_date_btn.set_sensitive(False)
        popover = Gtk.Popover()
        self.cal_widget = Gtk.Calendar()
        popover.add(self.cal_widget)
        self.cal_widget.show()
        self.cal_date_btn.set_popover(popover)
        box_easy.pack_start(self.cal_date_btn, False, False, 0)
        
        box_easy.pack_start(Gtk.Label(label=_("Saat:")), False, False, 0)
        self.spin_cal_h = Gtk.SpinButton.new_with_range(0, 23, 1)
        self.spin_cal_h.set_numeric(True)
        self.spin_cal_m = Gtk.SpinButton.new_with_range(0, 59, 1)
        self.spin_cal_m.set_numeric(True)
        box_easy.pack_start(self.spin_cal_h, False, False, 0)
        box_easy.pack_start(Gtk.Label(label=":"), False, False, 0)
        box_easy.pack_start(self.spin_cal_m, False, False, 0)
        self.stack_cal_ui.add_named(box_easy, "easy")
        
        self.entry_cal = Gtk.Entry()
        self.entry_cal.set_placeholder_text("Örn: Mon,Wed *-*-* 09:00:00")
        self.stack_cal_ui.add_named(self.entry_cal, "advanced")
        
        self.chk_adv = Gtk.CheckButton(label=_("Gelişmiş"))
        box_cal.pack_start(self.chk_adv, False, False, 0)
        
        self.chk_adv.connect("toggled", self.on_adv_toggled)
        self.chk_everyday.connect("toggled", self.on_everyday_toggled)
        self.cal_widget.connect("day-selected", self.on_cal_day_selected)
        
        self.stack.add_named(box_cal, "calendar")
        
        # Boot Box
        box_boot = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        box_boot.pack_start(Gtk.Label(label=_("Gecikme:")), False, False, 0)
        self.spin_boot = Gtk.SpinButton.new_with_range(0, 3600, 1)
        box_boot.pack_start(self.spin_boot, False, False, 0)
        box_boot.pack_start(Gtk.Label(label=_("Saniye")), False, False, 0)
        self.stack.add_named(box_boot, "boot")
        
        # Login Box
        box_login = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        box_login.pack_start(Gtk.Label(label=_("Gecikme:")), False, False, 0)
        self.spin_login = Gtk.SpinButton.new_with_range(0, 3600, 1)
        box_login.pack_start(self.spin_login, False, False, 0)
        box_login.pack_start(Gtk.Label(label=_("Saniye")), False, False, 0)
        self.stack.add_named(box_login, "login")
        
        grid.attach(self.stack, 1, 4, 1, 1)
        
        self.combo_type.connect("changed", lambda c: self.stack.set_visible_child_name(c.get_active_id()))
        
        if task:
            self.entry_name.set_text(task['name'])
            cmd_text = task['cmd']
            if cmd_text.startswith("gnome-terminal -- "):
                cmd_text = cmd_text.replace("gnome-terminal -- ", "", 1)
                self.switch_term.set_active(True)
            if cmd_text.startswith(CUSTOM_SCRIPTS_DIR):
                try:
                    with open(cmd_text, 'r') as f:
                        lines = f.readlines()
                        if lines and lines[0].startswith("#!"):
                            content = "".join(lines[1:])
                        else:
                            content = "".join(lines)
                        self.cmd_source.show_code(content.strip())
                except Exception:
                    self.cmd_source.set_command_text(cmd_text)
            else:
                self.cmd_source.set_command_text(cmd_text)
            self.combo_type.set_active_id(task['type'])
            if task['type'] == 'interval':
                self.spin_int.set_value(task['val_int'])
                self.combo_int_unit.set_active_id(task['val_unit'])
            elif task['type'] == 'calendar':
                self.entry_cal.set_text(task['val_cal'])
                self.chk_adv.set_active(False)
                self.on_adv_toggled(self.chk_adv)
            elif task['type'] == 'boot':
                self.spin_boot.set_value(task['val_delay'])
            elif task['type'] == 'login':
                self.spin_login.set_value(task['val_delay'])

        self.show_all()

    def on_adv_toggled(self, btn):
        if btn.get_active():
            if self.chk_everyday.get_active():
                date_str = "*-*-*"
            else:
                y, m, d = self.cal_widget.get_date()
                date_str = f"{y}-{m+1:02d}-{d:02d}"
            time_str = f"{int(self.spin_cal_h.get_value()):02d}:{int(self.spin_cal_m.get_value()):02d}:00"
            self.entry_cal.set_text(f"{date_str} {time_str}")
            self.stack_cal_ui.set_visible_child_name("advanced")
        else:
            val = self.entry_cal.get_text().strip()
            parts = val.split(" ")
            if len(parts) >= 2:
                if parts[0] == "*-*-*":
                    self.chk_everyday.set_active(True)
                else:
                    try:
                        y, m, d = parts[0].split("-")
                        self.cal_widget.select_month(int(m)-1, int(y))
                        self.cal_widget.select_day(int(d))
                        self.chk_everyday.set_active(False)
                        self.cal_date_btn.set_label(parts[0])
                    except: pass
                try:
                    h, m = parts[1].split(":")[:2]
                    self.spin_cal_h.set_value(int(h))
                    self.spin_cal_m.set_value(int(m))
                except: pass
            self.stack_cal_ui.set_visible_child_name("easy")
            
    def on_everyday_toggled(self, btn):
        self.cal_date_btn.set_sensitive(not btn.get_active())
        if not btn.get_active():
            y, m, d = self.cal_widget.get_date()
            self.cal_date_btn.set_label(f"{y}-{m+1:02d}-{d:02d}")
            
    def on_cal_day_selected(self, cal):
        y, m, d = cal.get_date()
        self.cal_date_btn.set_label(f"{y}-{m+1:02d}-{d:02d}")
        
    def get_cal_string(self):
        if self.chk_adv.get_active():
            return self.entry_cal.get_text()
        else:
            if self.chk_everyday.get_active():
                date_str = "*-*-*"
            else:
                y, m, d = self.cal_widget.get_date()
                date_str = f"{y}-{m+1:02d}-{d:02d}"
            return f"{date_str} {int(self.spin_cal_h.get_value()):02d}:{int(self.spin_cal_m.get_value()):02d}:00"

class AutostartManager(Gtk.Window):
    def __init__(self):
        super().__init__(title=_("Başlangıç Uygulamaları Yöneticisi"))
        self.set_default_size(800, 600)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.set_icon_name(APP_ICON)
        self.set_wmclass('baslangic-yoneticisi', 'baslangic-yoneticisi')
        self.current_selection = None
        self.load_settings()
        self.set_default_size(self.config.get("window_width", 800), self.config.get("window_height", 600))
        if self.config.get("window_maximized", False):
            self.maximize()
            
        hb = Gtk.HeaderBar()
        hb.set_show_close_button(True)
        hb.set_title(self.get_title())
        hb.set_subtitle(_("Sistem ve Kullanıcı uygulamalarını yönetin"))
        self.set_titlebar(hb)

        self.search_entry = Gtk.SearchEntry()
        self.search_entry.set_placeholder_text(_("Uygulama Ara..."))
        self.search_entry.connect("search-changed", self.on_search_changed)
        hb.pack_start(self.search_entry)

        if AppIndicator3:
            self.btn_tray = Gtk.Button()
            self.btn_tray.add(Gtk.Image.new_from_icon_name("go-down-symbolic", Gtk.IconSize.BUTTON))
            self.btn_tray.set_tooltip_text(_("Uygulamayı arka plana (Tray) gizle"))
            self.btn_tray.connect("clicked", self.on_tray_clicked)
            hb.pack_end(self.btn_tray)

        self.btn_remove = Gtk.Button()
        self.btn_remove.add(Gtk.Image.new_from_icon_name("user-trash-symbolic", Gtk.IconSize.BUTTON))
        self.btn_remove.set_tooltip_text(_("Kalıcı olarak sil"))
        self.btn_remove.connect("clicked", self.on_remove_clicked)
        self.btn_remove.get_style_context().add_class("destructive-action")
        self.btn_remove.set_sensitive(False)
        hb.pack_end(self.btn_remove)

        self.btn_stop = Gtk.Button()
        self.btn_stop.add(Gtk.Image.new_from_icon_name("media-playback-stop-symbolic", Gtk.IconSize.BUTTON))
        self.btn_stop.set_tooltip_text(_("Çalışan uygulamayı durdur (Kapat)"))
        self.btn_stop.connect("clicked", self.on_stop_clicked)
        self.btn_stop.set_sensitive(False)
        hb.pack_end(self.btn_stop)

        self.btn_start = Gtk.Button()
        self.btn_start.add(Gtk.Image.new_from_icon_name("media-playback-start-symbolic", Gtk.IconSize.BUTTON))
        self.btn_start.set_tooltip_text(_("Uygulamayı hemen çalıştırarak test et"))
        self.btn_start.connect("clicked", self.on_start_clicked)
        self.btn_start.set_sensitive(False)
        hb.pack_end(self.btn_start)

        self.btn_open = Gtk.Button()
        self.btn_open.add(Gtk.Image.new_from_icon_name("folder-open-symbolic", Gtk.IconSize.BUTTON))
        self.btn_open.set_tooltip_text(_("Dosya konumunu aç"))
        self.btn_open.connect("clicked", self.on_open_location_clicked)
        self.btn_open.set_sensitive(False)
        hb.pack_end(self.btn_open)

        self.btn_edit = Gtk.Button()
        self.btn_edit.add(Gtk.Image.new_from_icon_name("document-edit-symbolic", Gtk.IconSize.BUTTON))
        self.btn_edit.set_tooltip_text(_("Ayarları düzenle"))
        self.btn_edit.connect("clicked", self.on_edit_clicked)
        self.btn_edit.set_sensitive(False)
        hb.pack_end(self.btn_edit)

        self.btn_add = Gtk.Button()
        self.btn_add.add(Gtk.Image.new_from_icon_name("list-add-symbolic", Gtk.IconSize.BUTTON))
        self.btn_add.set_tooltip_text(_("Yeni uygulama veya script ekle"))
        self.btn_add.connect("clicked", self.on_add_clicked)
        self.btn_add.get_style_context().add_class("suggested-action")
        hb.pack_end(self.btn_add)

        hbox_main = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self.add(hbox_main)
        
        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.SLIDE_UP_DOWN)
        self.stack.connect("notify::visible-child-name", self.on_stack_page_changed)
        
        sidebar = Gtk.StackSidebar()
        sidebar.set_stack(self.stack)
        sidebar.set_size_request(160, -1)
        
        hbox_main.pack_start(sidebar, False, False, 0)
        hbox_main.pack_start(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL), False, False, 0)
        hbox_main.pack_start(self.stack, True, True, 0)

        paned = Gtk.Paned(orientation=Gtk.Orientation.VERTICAL)
        paned.set_position(300)
        
        # Kullanici listesi alani
        box_user = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box_user.set_margin_start(10)
        box_user.set_margin_end(10)
        box_user.set_margin_top(15)
        
        self.store_user = Gtk.ListStore(str, bool, str, str, str, bool, str, str, bool, int, str, bool, str)
        self.filter_user = self.store_user.filter_new()
        self.filter_user.set_visible_func(self.filter_func)
        
        lbl_user = Gtk.Label(xalign=0)
        lbl_user.set_markup(f"<span size='large' weight='bold' color='#2A7BDE'>{_('Kullanıcı Uygulamaları')}</span>")
        box_user.pack_start(lbl_user, False, False, 0)
        
        scroll_user = Gtk.ScrolledWindow()
        scroll_user.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.tree_user = self.create_treeview(self.filter_user)
        scroll_user.add(self.tree_user)
        box_user.pack_start(scroll_user, True, True, 0)
        
        # Sistem listesi alani
        self.box_sys = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.box_sys.set_margin_start(10)
        self.box_sys.set_margin_end(10)
        self.box_sys.set_margin_top(15)
        
        self.store_sys = Gtk.ListStore(str, bool, str, str, str, bool, str, str, bool, int, str, bool, str)
        self.filter_sys = self.store_sys.filter_new()
        self.filter_sys.set_visible_func(self.filter_func)
        
        lbl_sys = Gtk.Label(xalign=0)
        lbl_sys.set_markup(f"<span size='large' weight='bold' color='#E03C31'>{_('Sistem Uygulamaları')}</span>")
        self.box_sys.pack_start(lbl_sys, False, False, 0)
        
        scroll_sys = Gtk.ScrolledWindow()
        scroll_sys.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.tree_sys = self.create_treeview(self.filter_sys)
        scroll_sys.add(self.tree_sys)
        self.box_sys.pack_start(scroll_sys, True, True, 0)
        
        paned.pack1(box_user, True, False)
        paned.pack2(self.box_sys, True, False)
        self.box_sys.set_visible(self.config.get('show_sys_apps', True))
        
        page_apps = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        page_apps.pack_start(paned, True, True, 0)
        self.stack.add_titled(page_apps, "page_apps", _("Başlangıç"))
        
        # Ayarlar Sayfasi
        page_settings = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20)
        page_settings.set_margin_top(30)
        page_settings.set_margin_start(30)
        page_settings.set_margin_end(30)
        
        
        # Ayar 1: Yenileme Suresi
        box_interval = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=15)
        lbl_interval = Gtk.Label(label=_("Durum Tarama Sıklığı (Saniye):"), xalign=0)
        box_interval.pack_start(lbl_interval, True, True, 0)
        
        adj_interval = Gtk.Adjustment(value=self.config["refresh_interval"], lower=1, upper=30, step_increment=1)
        spin_interval = Gtk.SpinButton(adjustment=adj_interval, numeric=True)
        spin_interval.connect("value-changed", self.on_interval_changed)
        box_interval.pack_start(spin_interval, False, False, 0)
        
        page_settings.pack_start(box_interval, False, False, 0)
        
        # Ayar 2: Sabit Tray
        box_tray = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=15)
        lbl_tray = Gtk.Label(label=_("Sistem Çekmecesinde (Tray) Her Zaman Göster:"), xalign=0)
        box_tray.pack_start(lbl_tray, True, True, 0)
        
        sw_tray = Gtk.Switch()
        sw_tray.set_active(self.config["tray_always_visible"])
        sw_tray.connect("notify::active", self.on_tray_switch_changed)
        box_tray.pack_start(sw_tray, False, False, 0)
        
        page_settings.pack_start(box_tray, False, False, 0)
        
        # Ayar 3: Sistem Uygulamalarini Goster
        box_show_sys = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=15)
        lbl_show_sys = Gtk.Label(label=_("Sistem Uygulamalarını (Alt Liste) Göster:"), xalign=0)
        box_show_sys.pack_start(lbl_show_sys, True, True, 0)
        
        sw_show_sys = Gtk.Switch()
        sw_show_sys.set_active(self.config.get("show_sys_apps", True))
        sw_show_sys.connect("notify::active", self.on_show_sys_changed)
        box_show_sys.pack_start(sw_show_sys, False, False, 0)
        
        page_settings.pack_start(box_show_sys, False, False, 0)
        
        # Ayar 4: Pencere Boyutu
        box_reset = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=15)
        lbl_reset = Gtk.Label(label=_("Pencere Boyutu ve Pozisyonu:"), xalign=0)
        box_reset.pack_start(lbl_reset, True, True, 0)
        
        btn_reset = Gtk.Button(label=_("Varsayılan Boyuta Dön"))
        btn_reset.connect("clicked", self.on_reset_size_clicked)
        box_reset.pack_start(btn_reset, False, False, 0)
        
        page_settings.pack_start(box_reset, False, False, 0)
        
        # Linger ayari
        import shutil
        if shutil.which("loginctl"):
            page_settings.pack_start(Gtk.Separator(), False, False, 10)
            box_linger_main = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=15)
            
            box_linger_text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
            lbl_linger_title = Gtk.Label(label=_("<b>Gelişmiş Arka Plan İzni (Lingering)</b>"), use_markup=True, xalign=0)
            lbl_linger_desc = Gtk.Label(label=_("Bilgisayar açıldığında, siz henüz şifre girip oturum açmasanız bile\nzamanlanmış görevlerin (Sistem Açılışında - Boot) çalışabilmesi için gereklidir."), xalign=0)
            lbl_linger_desc.get_style_context().add_class("dim-label")
            box_linger_text.pack_start(lbl_linger_title, False, False, 0)
            box_linger_text.pack_start(lbl_linger_desc, False, False, 0)
            
            box_linger_main.pack_start(box_linger_text, True, True, 0)
            
            self.btn_linger = Gtk.Switch()
            self.btn_linger.connect("notify::active", self.on_linger_toggled)
            self.btn_linger.set_valign(Gtk.Align.CENTER)
            
            box_linger_main.pack_start(self.btn_linger, False, False, 0)
            
            page_settings.pack_start(box_linger_main, False, False, 0)
            self.check_linger_status()

        
        # Hakkinda Sayfasi
        page_about = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=15)
        page_about.set_margin_top(40)
        
        try:
            img = Gtk.Image.new_from_icon_name(APP_ICON, Gtk.IconSize.DIALOG)
            img.set_pixel_size(128)
            page_about.pack_start(img, False, False, 0)
        except: pass
        
        lbl_title = Gtk.Label(use_markup=True)
        lbl_title.set_markup("<span size='xx-large' weight='bold'>" + _("Başlangıç Uygulamaları Yöneticisi") + "</span>")
        page_about.pack_start(lbl_title, False, False, 0)
        
        lbl_desc = Gtk.Label(use_markup=True)
        lbl_desc.set_markup(f"<span size='large'>{_('Sürüm')}: {VERSION}\n{_('Geliştirici')}: Nikolayco</span>")
        lbl_desc.set_justify(Gtk.Justification.CENTER)
        page_about.pack_start(lbl_desc, False, False, 0)
        
        lbl_mail = Gtk.Label(use_markup=True)
        lbl_mail.set_markup("<span size='large'><a href='mailto:nikolayco@gmail.com'>nikolayco@gmail.com</a></span>")
        lbl_mail.set_justify(Gtk.Justification.CENTER)
        page_about.pack_start(lbl_mail, False, False, 0)
        
        lbl_gh = Gtk.Label(use_markup=True)
        lbl_gh.set_markup("<span size='large'><a href='https://github.com/Nikolayco/Gnome-Startup-Applications-Manager'>GitHub Sayfası</a></span>")
        page_about.pack_start(lbl_gh, False, False, 0)
        
        # Kayitlar (Logs) Sayfasi


        # SCHEDULER PAGE
        self.page_sched = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        import shutil
        if shutil.which("systemctl"):
            sched_toolbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
            self.btn_sched_add = Gtk.Button(label=_("Yeni Görev"))
            self.btn_sched_add.connect("clicked", self.on_sched_add)
            sched_toolbar.pack_start(self.btn_sched_add, False, False, 0)
            
            self.btn_sched_run = Gtk.Button(label=_("Şimdi Çalıştır"))
            self.btn_sched_run.set_sensitive(False)
            self.btn_sched_run.connect("clicked", self.on_sched_run)
            sched_toolbar.pack_start(self.btn_sched_run, False, False, 0)
            
            self.btn_sched_edit = Gtk.Button(label=_("Düzenle"))
            self.btn_sched_edit.set_sensitive(False)
            self.btn_sched_edit.connect("clicked", self.on_sched_edit)
            sched_toolbar.pack_start(self.btn_sched_edit, False, False, 0)
            
            self.btn_sched_rem = Gtk.Button(label=_("Sil"))
            self.btn_sched_rem.set_sensitive(False)
            self.btn_sched_rem.connect("clicked", self.on_sched_rem)
            sched_toolbar.pack_start(self.btn_sched_rem, False, False, 0)
            
            self.page_sched.pack_start(sched_toolbar, False, False, 0)
            
            # id, enabled, name, trigger_desc, next_run, cmd, type, val1, val2
            self.store_sched = Gtk.ListStore(str, bool, str, str, str, str, str, str, str)
            self.tree_sched = Gtk.TreeView(model=self.store_sched)
            self.tree_sched.connect("button-press-event", self.on_sched_tree_button_press)
            
            render_toggle_sched = Gtk.CellRendererToggle()
            render_toggle_sched.connect("toggled", self.on_sched_toggled)
            col_t = Gtk.TreeViewColumn(_("Aktif"), render_toggle_sched, active=1)
            self.tree_sched.append_column(col_t)
            self.tree_sched.append_column(Gtk.TreeViewColumn(_("Görev"), Gtk.CellRendererText(), text=2))
            self.tree_sched.append_column(Gtk.TreeViewColumn(_("Tetikleyici"), Gtk.CellRendererText(), text=3))
            self.tree_sched.append_column(Gtk.TreeViewColumn(_("Sıradaki Çalışma"), Gtk.CellRendererText(), text=4))
            
            scroll_sched = Gtk.ScrolledWindow()
            scroll_sched.add(self.tree_sched)
            self.page_sched.pack_start(scroll_sched, True, True, 0)
            
            sel_sched = self.tree_sched.get_selection()
            sel_sched.set_mode(Gtk.SelectionMode.MULTIPLE)
            sel_sched.connect("changed", self.on_sched_selection_changed)
            
        else:
            lbl_nosys = Gtk.Label(label=_("Sisteminizde systemd bulunamadığı için zamanlayıcı kullanılamıyor."))
            self.page_sched.pack_start(lbl_nosys, True, True, 0)
            
        self.stack.add_titled(self.page_sched, "page_sched", _("Zamanlayıcı"))
        self.stack.add_titled(page_settings, "page_settings", _("Ayarlar"))

        # KISAYOLLAR SAYFASI
        page_shortcuts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        page_shortcuts.set_margin_top(20)
        page_shortcuts.set_margin_start(20)
        page_shortcuts.set_margin_end(20)
        page_shortcuts.set_margin_bottom(20)

        lbl_sc_title = Gtk.Label(label=_("<b>Klavye Kısayolları</b>"), use_markup=True, xalign=0)
        lbl_sc_title.set_margin_bottom(15)
        page_shortcuts.pack_start(lbl_sc_title, False, False, 0)

        shortcuts_list = [
            ("Ctrl + N", _("Yeni başlangıç uygulaması ekle")),
            ("Ctrl + E", _("Seçili uygulamayı düzenle")),
            ("Ctrl + S", _("Seçili uygulamayı başlat")),
            ("Ctrl + K", _("Seçili uygulamayı durdur (öldür)")),
            ("Delete",   _("Seçili uygulamayı sil")),
            ("Ctrl + F", _("Arama kutusuna odaklan")),
        ]

        sc_store = Gtk.ListStore(str, str)
        for key, desc in shortcuts_list:
            sc_store.append([key, desc])

        sc_tree = Gtk.TreeView(model=sc_store)
        sc_tree.set_headers_visible(True)
        sc_tree.set_rules_hint(True)

        col_key = Gtk.TreeViewColumn(_("Kısayol"), Gtk.CellRendererText(), text=0)
        col_key.set_min_width(160)
        r_func = Gtk.CellRendererText()
        col_func = Gtk.TreeViewColumn(_("İşlev"), r_func, text=1)
        col_func.set_expand(True)
        sc_tree.append_column(col_key)
        sc_tree.append_column(col_func)

        sc_tree.set_can_focus(False)
        sc_tree.get_selection().set_mode(Gtk.SelectionMode.NONE)

        sc_scroll = Gtk.ScrolledWindow()
        sc_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sc_scroll.add(sc_tree)
        page_shortcuts.pack_start(sc_scroll, True, True, 0)

        self.stack.add_titled(page_shortcuts, "page_shortcuts", _("Klavye Kısayolları"))

        self.stack.add_titled(page_about, "page_about", _("Hakkında"))


        os.makedirs(AUTOSTART_DIR, exist_ok=True)
        os.makedirs(CUSTOM_SCRIPTS_DIR, exist_ok=True)
        
        wrapper_path = os.path.join(CUSTOM_SCRIPTS_DIR, "minimize_wrapper.sh")
        if not os.path.exists(wrapper_path):
            with open(wrapper_path, "w") as f:
                f.write(MINIMIZE_WRAPPER_SH_SOURCE)
            os.chmod(wrapper_path, 0o755)

        runner_path = os.path.join(CUSTOM_SCRIPTS_DIR, "runner.py")
        with open(runner_path, "w") as f:
            f.write(RUNNER_PY_SOURCE)
        os.chmod(runner_path, 0o755)

        self.migrate_terminal_desktop_files()

        self.load_apps()
        self.load_sched_tasks()
        self.setup_tray()
        self.connect("delete-event", self.on_delete_event)
        self.connect("key-press-event", self.on_key_press)
        self.refresh_status()
        self.timer_id = GLib.timeout_add_seconds(self.config["refresh_interval"], self.refresh_status)

    def on_stack_page_changed(self, stack, param):
        is_main = (stack.get_visible_child_name() == "page_apps")
        self.search_entry.set_visible(is_main)
        self.btn_add.set_visible(is_main)
        self.btn_edit.set_visible(is_main)
        self.btn_start.set_visible(is_main)
        self.btn_stop.set_visible(is_main)
        self.btn_remove.set_visible(is_main)
        if hasattr(self, 'btn_tray'):
            self.btn_tray.set_visible(is_main)

    def load_settings(self):
        import json
        self.settings_file = os.path.join(CUSTOM_SCRIPTS_DIR, "settings.json")
        self.config = {"refresh_interval": 3, "tray_always_visible": False, "show_sys_apps": True, "window_width": 800, "window_height": 600, "window_maximized": False}
        if os.path.exists(self.settings_file):
            try:
                with open(self.settings_file, "r") as f:
                    self.config.update(json.load(f))
            except: pass

    def save_settings(self):
        import json
        try:
            with open(self.settings_file, "w") as f:
                json.dump(self.config, f)
        except: pass

    def on_interval_changed(self, spin):
        self.config["refresh_interval"] = int(spin.get_value())
        self.save_settings()
        if hasattr(self, 'timer_id') and self.timer_id:
            GLib.source_remove(self.timer_id)
        self.timer_id = GLib.timeout_add_seconds(self.config["refresh_interval"], self.refresh_status)

    def on_show_sys_changed(self, switch, gparam):
        self.config["show_sys_apps"] = switch.get_active()
        self.save_settings()
        if hasattr(self, 'box_sys'):
            self.box_sys.set_visible(self.config["show_sys_apps"])

    def on_tray_switch_changed(self, switch, gparam):
        self.config["tray_always_visible"] = switch.get_active()
        self.save_settings()
        if self.indicator:
            self.indicator.set_status(AppIndicator3.IndicatorStatus.ACTIVE if self.config["tray_always_visible"] else AppIndicator3.IndicatorStatus.PASSIVE)

    def refresh_status(self):
        try:
            import subprocess, os, shlex
            res = subprocess.run(["ps", "-eo", "pid,ppid,%cpu,rss,args="], stdout=subprocess.PIPE, text=True)
            lines = res.stdout.strip().split("\n")
        except:
            lines = []
            
        procs_by_pid = {}
        children_by_ppid = {}
        for line in lines:
            parts = line.strip().split(maxsplit=4)
            if len(parts) >= 5:
                pid, ppid, cpu, rss, args = parts[0], parts[1], 0.0, 0.0, parts[4]
                try: cpu = float(parts[2])
                except: pass
                try: rss = float(parts[3])
                except: pass
                procs_by_pid[pid] = {'cpu': cpu, 'rss': rss, 'args': args}
                children_by_ppid.setdefault(ppid, []).append(pid)

        def get_usage(pid_str):
            t_cpu = procs_by_pid.get(pid_str, {}).get('cpu', 0.0)
            t_mem_kb = procs_by_pid.get(pid_str, {}).get('rss', 0.0)
            
            # Add direct children usage (runner spawns the actual command)
            for child_pid in children_by_ppid.get(pid_str, []):
                t_cpu += procs_by_pid.get(child_pid, {}).get('cpu', 0.0)
                t_mem_kb += procs_by_pid.get(child_pid, {}).get('rss', 0.0)

            if t_cpu > 0 or t_mem_kb > 0:
                mb = t_mem_kb / 1024.0
                if mb > 1024: return f"[{pid_str}] {mb/1024.0:.1f}GB | %{t_cpu:.1f}"
                return f"[{pid_str}] {mb:.0f}MB | %{t_cpu:.1f}"
            return f"[{pid_str}]"

        def is_running(row):
            filename = row[7]
            cmd = row[3]
            
            pid_file = os.path.join(CUSTOM_SCRIPTS_DIR, "pids", f"{filename}.pid")
            if os.path.exists(pid_file):
                try:
                    with open(pid_file, "r") as f:
                        pid = f.read().strip()
                    if pid in procs_by_pid:
                        args = procs_by_pid[pid]['args']
                        if "runner.py" in args and filename in args:
                            return True, get_usage(pid)
                        elif args:
                            return False, ""
                except: pass
                
            try:
                clean_cmd = cmd.replace("%f", "").replace("%F", "").replace("%u", "").replace("%U", "")
                parts = shlex.split(clean_cmd)
                if not parts: return False, ""
                if parts[0] == "gnome-terminal" and "--" in parts:
                    idx = parts.index("--")
                    target = parts[idx+1] if len(parts) > idx+1 else parts[0]
                else:
                    target = parts[0]
                if target in ["bash", "sh", "python3", "python"] or os.path.basename(target) in ["bash", "sh", "python3", "python"]:
                    for arg in parts[1:]:
                        if not arg.startswith("-"):
                            target = arg
                            break

                if "runner.py" in target: return False, ""
                    
                base = os.path.basename(target)
                search_term = target if "/" in target else base
                if search_term in ["bash", "sh", "env"]: return False, ""
                
                for pid, info in procs_by_pid.items():
                    if search_term in info['args']:
                        return True, get_usage(pid)
                return False, ""
            except: 
                return False, ""

        for row in self.store_user: 
            is_run, usage = is_running(row)
            if row[11] != is_run: row[11] = is_run
            if row[12] != usage: row[12] = usage
        for row in self.store_sys: 
            is_run, usage = is_running(row)
            if row[11] != is_run: row[11] = is_run
            if row[12] != usage: row[12] = usage
        
        if getattr(self, 'current_selection_paths', []) and getattr(self, 'current_model', None):
            try:
                m = self.current_model
                self.btn_stop.set_sensitive(any(m[m.get_iter(p)][11] for p in self.current_selection_paths))
                self.btn_start.set_sensitive(not all(m[m.get_iter(p)][11] for p in self.current_selection_paths))
            except: pass
            
        # Refresh scheduler next runs
        if hasattr(self, 'store_sched'):
            import subprocess
            next_runs = {}
            timer_res = subprocess.run(["systemctl", "--user", "list-timers", "--all", "--no-pager"], stdout=subprocess.PIPE, text=True)
            for line in timer_res.stdout.splitlines():
                if "gsam-" in line and ".timer" in line:
                    parts = line.strip().split()
                    if len(parts) >= 2 and parts[0] != "-":
                        timer_name = [p for p in parts if p.endswith(".timer") and p.startswith("gsam-")]
                        if timer_name:
                            next_runs[timer_name[0]] = f"{parts[0]} {parts[1]}"
            for row in self.store_sched:
                t_id = row[0]
                n_run = next_runs.get(f"{t_id}.timer", "-")
                if row[4] != n_run: row[4] = n_run
                
        return True

    def on_tray_clicked(self, widget):
        if self.indicator:
            self.indicator.set_status(AppIndicator3.IndicatorStatus.ACTIVE)
        self.hide()
        
    def restore_from_tray(self):
        if self.indicator:
            self.indicator.set_status(AppIndicator3.IndicatorStatus.PASSIVE)
        self.present()

    def on_reset_size_clicked(self, widget):
        self.unmaximize()
        self.resize(800, 600)
        self.config["window_width"] = 800
        self.config["window_height"] = 600
        self.config["window_maximized"] = False
        self.save_settings()

    def on_key_press(self, widget, event):
        if self.stack.get_visible_child_name() != "page_apps": return False
        keyname = Gdk.keyval_name(event.keyval)
        ctrl = event.state & Gdk.ModifierType.CONTROL_MASK
        
        if ctrl:
            if keyname == "n" or keyname == "N":
                self.on_add_clicked(None)
                return True
            elif keyname == "e" or keyname == "E":
                if self.current_selection: self.on_edit_clicked(None)
                return True
            elif keyname == "s" or keyname == "S":
                if self.current_selection: self.on_start_clicked(None)
                return True
            elif keyname == "k" or keyname == "K":
                if self.current_selection: self.on_stop_clicked(None)
                return True
        else:
            if keyname == "Delete":
                if self.current_selection: self.on_remove_clicked(None)
                return True
        return False

    def on_delete_event(self, widget, event):
        try:
            is_max = self.get_window().get_state() & Gdk.WindowState.MAXIMIZED
            self.config["window_maximized"] = bool(is_max)
            if not is_max:
                w, h = self.get_size()
                self.config["window_width"] = w
                self.config["window_height"] = h
            self.save_settings()
        except: pass
        Gtk.main_quit()
        return False

    def setup_tray(self):
        self.indicator = None
        if AppIndicator3:
            self.indicator = AppIndicator3.Indicator.new("gnome-startup-manager-indicator", APP_ICON, AppIndicator3.IndicatorCategory.APPLICATION_STATUS)
            if self.config["tray_always_visible"]:
                self.indicator.set_status(AppIndicator3.IndicatorStatus.ACTIVE)
            else:
                self.indicator.set_status(AppIndicator3.IndicatorStatus.PASSIVE)
            self.update_tray_menu()

    def update_tray_menu(self):
        if not self.indicator: return
        menu = Gtk.Menu()
        item_title = Gtk.MenuItem(label=_("-- Hızlı Başlat --"))
        item_title.set_sensitive(False)
        menu.append(item_title)
        count = 0
        for row in self.store_user:
            count += 1
            item = Gtk.MenuItem(label=row[2])
            item.connect("activate", self.on_tray_execute, row[3])
            menu.append(item)
        if count == 0:
            empty = Gtk.MenuItem(label=_("Uygulama bulunamadı"))
            empty.set_sensitive(False)
            menu.append(empty)
        menu.append(Gtk.SeparatorMenuItem())
        item_show = Gtk.MenuItem(label=_("⚙️ Yöneticiyi Aç"))
        item_show.connect("activate", lambda w: self.restore_from_tray())
        menu.append(item_show)
        item_quit = Gtk.MenuItem(label=_("❌ Çıkış Yap"))
        item_quit.connect("activate", Gtk.main_quit)
        menu.append(item_quit)
        menu.show_all()
        self.indicator.set_menu(menu)

    def on_tray_execute(self, widget, cmd):
        try:
            cmd_clean = cmd.replace("%f", "").replace("%u", "").replace("%F", "").replace("%U", "")
            subprocess.Popen(shlex.split(cmd_clean), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except: pass


    def create_icon_menu_item(self, icon_name, label_text):
        item = Gtk.MenuItem()
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        icon = Gtk.Image.new_from_icon_name(icon_name, Gtk.IconSize.MENU)
        label = Gtk.Label(label=label_text, xalign=0)
        box.pack_start(icon, False, False, 0)
        box.pack_start(label, True, True, 0)
        item.add(box)
        return item

    def on_open_location_clicked(self, widget):
        if self.current_selection:
            model, treeiter = self.current_selection
            path = model[treeiter][6]
            if os.path.exists(path):
                subprocess.Popen(["xdg-open", os.path.dirname(path)])

    def on_tree_button_press(self, treeview, event):
        if event.button == 3:
            path_info = treeview.get_path_at_pos(int(event.x), int(event.y))
            if path_info:
                path, col, cell_x, cell_y = path_info
                treeview.set_cursor(path, col, 0)
                
                is_running = False
                is_all_running = False
                if getattr(self, 'current_selection_paths', []) and getattr(self, 'current_model', None):
                    model = self.current_model
                    is_running = any(model[model.get_iter(p)][11] for p in self.current_selection_paths)
                    is_all_running = all(model[model.get_iter(p)][11] for p in self.current_selection_paths)

                menu = Gtk.Menu()
                # Add custom CSS class for modern rounded look if supported
                context = menu.get_style_context()
                context.add_class("csd")
                
                item_start = self.create_icon_menu_item("media-playback-start-symbolic", _("Başlat"))
                item_start.connect("activate", self.on_start_clicked)
                item_start.set_sensitive(not is_all_running)
                menu.append(item_start)
                
                item_stop = self.create_icon_menu_item("media-playback-stop-symbolic", _("Durdur"))
                item_stop.connect("activate", self.on_stop_clicked)
                item_stop.set_sensitive(is_running)
                menu.append(item_stop)
                
                item_edit = self.create_icon_menu_item("document-edit-symbolic", _("Düzenle"))
                item_edit.connect("activate", self.on_edit_clicked)
                menu.append(item_edit)
                
                item_remove = self.create_icon_menu_item("user-trash-symbolic", _("Sil"))
                item_remove.connect("activate", self.on_remove_clicked)
                menu.append(item_remove)
                
                menu.append(Gtk.SeparatorMenuItem())
                
                item = self.create_icon_menu_item("folder-open-symbolic", _("Dosya Konumunu Aç"))
                item.connect("activate", self.on_open_location_clicked)
                menu.append(item)
                
                menu.show_all()
                menu.popup_at_pointer(event)
                return True
        return False

    def on_sched_tree_button_press(self, treeview, event):
        if event.button == 3:
            path_info = treeview.get_path_at_pos(int(event.x), int(event.y))
            if path_info:
                path, col, cell_x, cell_y = path_info
                treeview.set_cursor(path, col, 0)
                menu = Gtk.Menu()
                context = menu.get_style_context()
                context.add_class("csd")
                
                item_run = self.create_icon_menu_item("media-playback-start-symbolic", _("Şimdi Çalıştır"))
                item_run.connect("activate", self.on_sched_run)
                menu.append(item_run)
                
                item_edit = self.create_icon_menu_item("document-edit-symbolic", _("Düzenle"))
                item_edit.connect("activate", self.on_sched_edit)
                menu.append(item_edit)
                
                item_rem = self.create_icon_menu_item("user-trash-symbolic", _("Sil"))
                item_rem.connect("activate", self.on_sched_rem)
                menu.append(item_rem)
                
                menu.append(Gtk.SeparatorMenuItem())
                
                item = self.create_icon_menu_item("folder-open-symbolic", _("Dosya Konumunu Aç"))
                item.connect("activate", self.on_sched_open_location)
                menu.append(item)
                
                menu.show_all()
                menu.popup_at_pointer(event)
                return True
        return False

    def on_sched_open_location(self, widget):
        selection = self.tree_sched.get_selection()
        model, treeiter = selection.get_selected()
        if treeiter:
            task_id = model[treeiter][0]
            path = os.path.expanduser(f"~/.config/systemd/user/{task_id}.service")
            if os.path.exists(path):
                subprocess.Popen(["xdg-open", os.path.dirname(path)])

    def on_search_changed(self, widget):
        self.filter_user.refilter()
        self.filter_sys.refilter()

    def filter_func(self, model, iter, data):
        query = self.search_entry.get_text().lower()
        if not query: return True
        return query in model[iter][2].lower()

    def create_treeview(self, model):
        tree = Gtk.TreeView(model=model)
        tree.set_rules_hint(True)
        tree.connect("row-activated", self.on_row_activated)
        tree.connect("button-press-event", self.on_tree_button_press)
        selection = tree.get_selection()
        selection.set_mode(Gtk.SelectionMode.MULTIPLE)
        selection.connect("changed", self.on_selection_changed, tree)
        
        render_toggle = Gtk.CellRendererToggle()
        render_toggle.connect("toggled", self.on_app_toggled, model)
        col_toggle = Gtk.TreeViewColumn(_("Aktif"), render_toggle, active=1)
        tree.append_column(col_toggle)

        col_name = Gtk.TreeViewColumn(_("Uygulama Adı"))
        col_name.set_resizable(True)
        col_name.set_expand(True)
        render_icon = Gtk.CellRendererPixbuf()
        render_icon.set_property("stock-size", Gtk.IconSize.DND)
        col_name.pack_start(render_icon, False)
        col_name.add_attribute(render_icon, "icon-name", 0)
        render_name = Gtk.CellRendererText()
        render_name.set_property("weight", 600)
        col_name.pack_start(render_name, True)
        col_name.add_attribute(render_name, "text", 2)
        tree.append_column(col_name)

        render_usage = Gtk.CellRendererText()
        render_usage.set_property("foreground", "#888888")
        col_usage = Gtk.TreeViewColumn(_("Kaynak"), render_usage, text=12)
        tree.append_column(col_usage)

        col_status = Gtk.TreeViewColumn(_("Durum"))
        render_status = Gtk.CellRendererText()
        col_status.pack_start(render_status, False)
        def format_status(c, cell, m, i, d):
            if m[i][11]:
                t = _("Çalışıyor")
                cell.set_property("markup", f"<span foreground='#2ca02c'>🟢 {t}</span>")
            else:
                t = _("Durdu")
                cell.set_property("markup", f"<span foreground='#7f7f7f'>⚪ {t}</span>")
        col_status.set_cell_data_func(render_status, format_status)
        tree.append_column(col_status)

        col_cmd = Gtk.TreeViewColumn(_("Komut"))
        col_cmd.set_resizable(True)
        col_cmd.set_expand(True)
        render_cmd = Gtk.CellRendererText()
        render_cmd.set_property("ellipsize", 3)
        render_cmd.set_property("foreground", "gray")
        col_cmd.pack_start(render_cmd, True)
        col_cmd.add_attribute(render_cmd, "text", 3)
        tree.append_column(col_cmd)
        
        col_term = Gtk.TreeViewColumn(_("Terminal"))
        render_term = Gtk.CellRendererText()
        col_term.pack_start(render_term, False)
        def format_term(c, cell, m, i, d):
            if not m[i][8]: cell.set_property("text", _("-"))
            else:
                s = m[i][10]
                if s == "maximize": cell.set_property("text", _("Evet (Max)"))
                elif s == "minimize": cell.set_property("text", _("Evet (Min)"))
                else: cell.set_property("text", _("Evet (Normal)"))
        col_term.set_cell_data_func(render_term, format_term)
        tree.append_column(col_term)

        col_delay = Gtk.TreeViewColumn(_("Gecikme"))
        render_delay = Gtk.CellRendererText()
        col_delay.pack_start(render_delay, False)
        col_delay.set_cell_data_func(render_delay, lambda c, cell, m, i, d: cell.set_property("text", f"{m[i][9]} sn" if m[i][9]>0 else _("-")))
        tree.append_column(col_delay)
        
        return tree

    def on_app_toggled(self, widget, path, filter_model):
        treeiter = filter_model.get_iter(path)
        self.toggle_desktop_entry(filter_model[treeiter][7], not filter_model[treeiter][1])
        self.load_apps()

    def toggle_desktop_entry(self, filename, enabled):
        """Toggle Hidden / X-GNOME-Autostart-enabled in-place without clobbering
        foreign/system keys (OnlyShowIn, AutostartCondition, X-GNOME-Autostart-Phase)
        or wrapping system daemons in runner.py."""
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
            with open(path, 'r', encoding='utf-8', errors='ignore') as f:
                in_desktop_entry = None  # None before first header so headerless snippets still parse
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
                        cmd = val
                    elif key_s == "Comment":
                        raw_comment = val
                    elif key_s.startswith("Comment[") and key_s.endswith("]"):
                        tag = key_s[8:-1].split("@")[0].split(".")[0].lower()
                        if tag == lang_code or tag.split("_")[0] == lang_code:
                            if localized_comment is None or tag == lang_code:
                                localized_comment = val
                    elif key_s == "Icon":
                        icon = val.strip() or "application-x-executable"
                    elif key_s == "X-GNOME-Autostart-Delay":
                        try:
                            delay = int(val.strip())
                        except ValueError:
                            pass
                    elif low_key == "terminal" and val.strip().lower() == "true":
                        terminal = True
                    elif (low_key == "hidden" and val.strip().lower() == "true") or (
                        low_key == "x-gnome-autostart-enabled" and val.strip().lower() == "false"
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
            # Reliable path: the command was stashed verbatim when this entry was
            # written, so there is no need to reverse-engineer it from Exec=.
            cmd = decode_desktop_value(gsam_cmd)
            if gsam_terminal is not None: terminal = (gsam_terminal == "true")
            if gsam_term_size is not None: term_size = gsam_term_size
        else:
            # Legacy fallback for entries written before X-GSAM-Cmd existed (or
            # hand-edited/foreign .desktop files): reconstruct the original
            # command by stripping the known terminal/runner.py wrapper shapes.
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

            # Clean up runner wrapper from cmd
            while "runner.py" in cmd:
                try:
                    parts = shlex.split(cmd)
                    idx = -1
                    for i, p in enumerate(parts):
                        if "runner.py" in p:
                            idx = i
                            break
                    if idx != -1 and len(parts) > idx + 2:
                        base_cmd = parts[idx+2]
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
                        except: break
                    break
        is_sys_actual = os.path.exists(os.path.join(SYS_AUTOSTART_DIR, os.path.basename(path)))
        return AutostartApp(
            os.path.basename(path), name, cmd, comment, hidden, is_sys_actual,
            path, icon, terminal, delay, term_size, extra_keys=extra_keys,
        )

    def load_apps(self):
        self.store_user.clear()
        self.store_sys.clear()
        paths = []
        if os.path.exists(AUTOSTART_DIR): paths.extend(glob.glob(os.path.join(AUTOSTART_DIR, "*.desktop")))
        if os.path.exists(SYS_AUTOSTART_DIR): paths.extend(glob.glob(os.path.join(SYS_AUTOSTART_DIR, "*.desktop")))
        seen = {}
        for p in paths:
            fname = os.path.basename(p)
            if fname not in seen: seen[fname] = os.path.join(AUTOSTART_DIR, fname) if os.path.exists(os.path.join(AUTOSTART_DIR, fname)) else p
        all_apps = []
        for fname, path in seen.items():
            app = self.parse_desktop_file(path)
            if app.cmd: all_apps.append(app)
        all_apps.sort(key=lambda x: x.name.lower())
        for app in all_apps:
            row = [app.icon, app.enabled, app.name, app.cmd, app.comment, app.is_sys, app.path, app.filename, app.terminal, app.delay, app.term_size, False, ""]
            if app.is_sys: self.store_sys.append(row)
            else: self.store_user.append(row)
        if hasattr(self, 'indicator'): self.update_tray_menu()

    def on_selection_changed(self, selection, treeview):
        model, paths = selection.get_selected_rows()
        if paths:
            other = self.tree_sys if treeview == self.tree_user else self.tree_user
            other.get_selection().unselect_all()
            self.current_selection_paths = paths
            self.current_model = model
            self.current_selection = (model, model.get_iter(paths[0]))
            self.btn_start.set_sensitive(not all(model[model.get_iter(p)][11] for p in paths))
            self.btn_stop.set_sensitive(any(model[model.get_iter(p)][11] for p in paths))
            self.btn_remove.set_sensitive(True)
            self.btn_edit.set_sensitive(len(paths) == 1)
            self.btn_open.set_sensitive(len(paths) == 1)
        else:
            if not self.tree_user.get_selection().get_selected_rows()[1] and not self.tree_sys.get_selection().get_selected_rows()[1]:
                self.current_selection_paths = []
                self.current_model = None
                self.current_selection = None
                self.btn_start.set_sensitive(False)
                self.btn_stop.set_sensitive(False)
                self.btn_remove.set_sensitive(False)
                self.btn_edit.set_sensitive(False)
                self.btn_open.set_sensitive(False)

    def on_row_activated(self, treeview, path, column):
        self.on_edit_clicked(None)

    def migrate_terminal_desktop_files(self):
        """Rewrite entries created by this app before X-GSAM-Cmd existed, so
        their command no longer needs to be reverse-engineered from Exec=."""
        if not os.path.isdir(AUTOSTART_DIR):
            return
        for fname in os.listdir(AUTOSTART_DIR):
            if not fname.endswith(".desktop"):
                continue
            path = os.path.join(AUTOSTART_DIR, fname)
            try:
                with open(path, 'r', encoding='utf-8', errors='ignore') as f:
                    content = f.read()
            except Exception:
                continue
            if "X-GSAM-Cmd=" in content:
                continue  # already in the robust format
            exec_line = None
            for line in content.splitlines():
                if line.startswith("Exec="):
                    exec_line = line.split("=", 1)[1]
                    break
            if not exec_line or "runner.py" not in exec_line:
                continue  # not an entry created by this app; leave it alone
            try:
                app = self.parse_desktop_file(path)
                if not app.cmd:
                    continue
                self.write_desktop_file(app.filename, app.name, app.cmd, app.comment, app.terminal, app.term_size, app.delay, app.enabled, app.icon)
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
        runner_exec = f'python3 {shlex.quote(runner_path)} {shlex.quote(pid_file)} {shlex.quote(base_cmd)} {shlex.quote(log_file)} {terminal_flag}'

        if terminal:
            term = "gnome-terminal"
            if not shutil.which("gnome-terminal"):
                for candidate in ("ptyxis", "kgx", "x-terminal-emulator", "xfce4-terminal", "xterm"):
                    if shutil.which(candidate):
                        term = candidate
                        break

            if term in ("gnome-terminal", "ptyxis", "kgx"):
                if term == "gnome-terminal" and term_size == "maximize":
                    final_cmd = f"gnome-terminal --maximize -- {runner_exec}"
                elif term == "gnome-terminal" and term_size == "minimize":
                    final_cmd = f'gnome-terminal --title="MINIMIZE_{safe_name}" -- {runner_exec}'
                elif term == "ptyxis" and term_size == "maximize":
                    final_cmd = f"ptyxis --maximize -- {runner_exec}"
                else:
                    final_cmd = f"{term} -- {runner_exec}"
            else:
                final_cmd = f'{term} -e "{runner_exec}"'
        else:
            final_cmd = runner_exec

        icon_val = (icon or "application-x-executable").strip()
        en_str = "true" if enabled else "false"
        hidden_str = "false" if enabled else "true"
        clean_name = name.replace("\n", " ").strip()
        clean_comment = (comment or "").replace("\n", " ").strip()
        content = (
            f"[Desktop Entry]\nType=Application\nName={clean_name}\nExec={final_cmd}\n"
            f"Comment={clean_comment}\nIcon={icon_val}\nTerminal=false\n"
            f"Hidden={hidden_str}\nX-GNOME-Autostart-enabled={en_str}\n"
        )
        if delay > 0:
            content += f"X-GNOME-Autostart-Delay={delay}\n"
        for k, v in (extra_keys or {}).items():
            if k in ("OnlyShowIn", "NotShowIn", "Path", "StartupNotify"):
                content += f"{k}={v}\n"
        content += f"X-GSAM-Cmd={encode_desktop_value(cmd)}\n"
        content += f"X-GSAM-Terminal={'true' if terminal else 'false'}\n"
        content += f"X-GSAM-TermSize={term_size or 'normal'}\n"
        with open(path, 'w', encoding='utf-8') as f:
            f.write(content)

    def save_custom_script(self, filename, code):
        script_path = os.path.join(CUSTOM_SCRIPTS_DIR, filename.replace('.desktop', '.sh'))
        with open(script_path, 'w', encoding='utf-8') as f:
            f.write("#!/usr/bin/env bash\n" + code + "\n")
        os.chmod(script_path, 0o755)
        return script_path

    def on_add_clicked(self, widget):
        import os
        dialog = AppDialog(self, _("Yeni Başlangıç Öğesi Ekle"))
        while True:
            if dialog.run() == Gtk.ResponseType.OK:
                name = dialog.entry_name.get_text().strip()
                is_code = dialog.cmd_source.is_code_mode()
                cmd = dialog.cmd_source.get_command_text()

                if not name and cmd:
                    if is_code:
                        name = "Ozel Kod"
                    else:
                        name = os.path.splitext(os.path.basename(cmd.split()[0]))[0].title()
                    dialog.entry_name.set_text(name)

                if not name or not cmd:
                    err = Gtk.MessageDialog(transient_for=dialog, flags=0, message_type=Gtk.MessageType.ERROR, buttons=Gtk.ButtonsType.OK, text=_("Eksik Bilgi!"))
                    err.format_secondary_text(_("Lütfen isim ve komut kısımlarını boş bırakmayınız."))
                    err.run()
                    err.destroy()
                    continue

                comment = dialog.entry_comment.get_text()
                terminal = dialog.check_terminal.get_active()
                term_size = dialog.combo_term_size.get_active_id()
                delay = int(dialog.spin_delay.get_value())
                icon = dialog.original_icon

                file_id = name.lower().replace(" ", "-").replace("/", "") + ".desktop"
                if is_code:
                    cmd = self.save_custom_script(file_id, cmd)
                    
                self.write_desktop_file(file_id, name, cmd, comment, terminal, term_size, delay, True)
                self.load_apps()
                break
            else:
                break
        dialog.destroy()

    def on_edit_clicked(self, widget):
        if not self.current_selection: return
        model, treeiter = self.current_selection
        app = self.parse_desktop_file(model[treeiter][6])
        dialog = AppDialog(self, _("Öğeyi Düzenle"), app)
        while True:
            if dialog.run() == Gtk.ResponseType.OK:
                name = dialog.entry_name.get_text().strip()
                is_code = dialog.cmd_source.is_code_mode()
                cmd = dialog.cmd_source.get_command_text()

                if not name and cmd:
                    if is_code:
                        name = "Ozel Kod"
                    else:
                        name = os.path.splitext(os.path.basename(cmd.split()[0]))[0].title()
                    dialog.entry_name.set_text(name)

                if not name or not cmd:
                    err = Gtk.MessageDialog(transient_for=dialog, flags=0, message_type=Gtk.MessageType.ERROR, buttons=Gtk.ButtonsType.OK, text=_("Eksik Bilgi!"))
                    err.format_secondary_text(_("Lütfen isim ve komut kısımlarını boş bırakmayınız."))
                    err.run()
                    err.destroy()
                    continue

                comment = dialog.entry_comment.get_text()
                terminal = dialog.check_terminal.get_active()
                term_size = dialog.combo_term_size.get_active_id()
                delay = int(dialog.spin_delay.get_value())
                icon = dialog.original_icon

                if is_code:
                    cmd = self.save_custom_script(app.filename, cmd)
                    
                self.write_desktop_file(app.filename, name, cmd, comment, terminal, term_size, delay, app.enabled)
                self.load_apps()
                break
            else:
                break
        dialog.destroy()

    def on_remove_clicked(self, widget):
        if not getattr(self, 'current_selection_paths', []): return
        model = self.current_model
        count = len(self.current_selection_paths)
        msg = _("Bu öğeyi silmek istediğinize emin misiniz?") if count == 1 else _(f"Seçili {count} öğeyi silmek istediğinize emin misiniz?")
        dialog = Gtk.MessageDialog(transient_for=self, flags=0, message_type=Gtk.MessageType.QUESTION,
                                   buttons=Gtk.ButtonsType.YES_NO, text=msg)
        if dialog.run() == Gtk.ResponseType.YES:
            paths = [Gtk.TreePath(p) for p in self.current_selection_paths]
            paths.sort(reverse=True)
            for path in paths:
                treeiter = model.get_iter(path)
                filename = model[treeiter][7]
                user_path = os.path.join(AUTOSTART_DIR, filename)
                sys_path = os.path.join(SYS_AUTOSTART_DIR, filename)
                
                deleted = False
                if os.path.exists(user_path):
                    os.remove(user_path)
                    deleted = True
                
                if model == getattr(self, 'store_sys', None) and os.path.exists(sys_path):
                    import subprocess
                    subprocess.run(["pkexec", "rm", "-f", sys_path])
                    deleted = True
                    
                if not deleted and os.path.exists(sys_path):
                    # fallback just in case model check fails
                    import subprocess
                    subprocess.run(["pkexec", "rm", "-f", sys_path])
            self.load_apps()
        dialog.destroy()

    def on_stop_clicked(self, widget):
        if not getattr(self, 'current_selection_paths', []): return
        model = self.current_model
        for path in self.current_selection_paths:
            treeiter = model.get_iter(path)
            filename = model[treeiter][7]
            cmd = model[treeiter][3]
            
            import os, subprocess, shlex
            pid_file = os.path.join(CUSTOM_SCRIPTS_DIR, "pids", f"{filename}.pid")
            killed = False
            if os.path.exists(pid_file):
                try:
                    with open(pid_file, "r") as f:
                        pid = f.read().strip()
                    if pid.isdigit():
                        res = subprocess.run(["kill", "-TERM", pid], capture_output=True)
                        if res.returncode == 0:
                            killed = True
                except: pass
                
            if not killed:
                try:
                    clean_cmd = cmd.replace("%f", "").replace("%u", "").replace("%F", "").replace("%U", "")
                    parts = shlex.split(clean_cmd)
                    if not parts: continue
                    if parts[0] == "gnome-terminal" and "--" in parts:
                        idx = parts.index("--")
                        target = parts[idx+1] if len(parts) > idx+1 else parts[0]
                    else:
                        target = parts[0]
                        
                    base_target = os.path.basename(target)
                    if base_target in ["bash", "sh", "python3", "python"]:
                        for arg in parts[1:]:
                            if not arg.startswith("-"):
                                target = arg
                                break 
                            
                    base = os.path.basename(target)
                    search_term = target if "/" in target else base
                    if search_term in ["bash", "sh", "env"]: continue
                    subprocess.run(["pkill", "-9", "-f", search_term])
                except: pass
                
            # Always clean up stale PID files
            if os.path.exists(pid_file):
                try: os.remove(pid_file)
                except: pass
                
        self.refresh_status()

    def on_start_clicked(self, widget):
        if not self.current_selection: return
        model, treeiter = self.current_selection
        try:
            filepath = model[treeiter][6]
            exec_cmd = None
            
            # Read Exec line directly from the .desktop file if it exists
            if filepath and os.path.exists(filepath):
                with open(filepath, 'r', encoding='utf-8', errors='ignore') as f:
                    for line in f:
                        if line.startswith("Exec="):
                            exec_cmd = line.strip().split("=", 1)[1]
                            break
                            
            if exec_cmd:
                # Launch exact desktop file command (which includes runner.py for PID tracking)
                exec_cmd = exec_cmd.replace("%f", "").replace("%u", "").replace("%F", "").replace("%U", "")
                try:
                    subprocess.Popen(shlex.split(exec_cmd), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                except Exception as e:
                    dialog = Gtk.MessageDialog(
                        transient_for=self,
                        flags=0,
                        message_type=Gtk.MessageType.ERROR,
                        buttons=Gtk.ButtonsType.OK,
                        text="Başlatma Hatası",
                    )
                    dialog.format_secondary_text(f"Uygulama başlatılamadı (Örn: terminal yüklü değil):\n{str(e)}")
                    dialog.run()
                    dialog.destroy()
            else:
                # Fallback to model command if file doesn't exist
                cmd = model[treeiter][3]
                if cmd:
                    cmd_clean = cmd.replace("%f", "").replace("%u", "").replace("%F", "").replace("%U", "")
                    is_terminal = model[treeiter][8]
                    term_size = model[treeiter][10]
                    
                    if is_terminal:
                        if term_size == "maximize":
                            final_cmd = f"gnome-terminal --maximize -- {cmd_clean}"
                        elif term_size == "minimize":
                            safe_name = "".join([c for c in model[treeiter][2] if c.isalnum()])
                            final_cmd = f'gnome-terminal --title="MINIMIZE_{safe_name}" -- {cmd_clean}'
                        else:
                            final_cmd = f"gnome-terminal -- {cmd_clean}"
                    else:
                        final_cmd = cmd_clean
                        
                    subprocess.Popen(shlex.split(final_cmd), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception as e:
            d = Gtk.MessageDialog(transient_for=self, flags=0, message_type=Gtk.MessageType.ERROR, buttons=Gtk.ButtonsType.OK, text=_("Çalıştırma Hatası!"))
            d.format_secondary_text(str(e))
            d.run()
            d.destroy()


    def check_linger_status(self):
        if not hasattr(self, 'btn_linger'): return
        import subprocess, os
        # Loginctl show-user $USER --property=Linger
        res = subprocess.run(["loginctl", "show-user", os.getenv("USER"), "--property=Linger"], stdout=subprocess.PIPE, text=True)
        is_linger = "Linger=yes" in res.stdout
        
        self.btn_linger.handler_block_by_func(self.on_linger_toggled)
        self.btn_linger.set_active(is_linger)
        self.btn_linger.handler_unblock_by_func(self.on_linger_toggled)

    def on_linger_toggled(self, widget, *args):
        import subprocess, os
        enable = widget.get_active()
        cmd = "enable-linger" if enable else "disable-linger"
        subprocess.run(["loginctl", cmd, os.getenv("USER")])
        self.check_linger_status()

    def on_sched_toggled(self, widget, path):
        treeiter = self.store_sched.get_iter(path)
        current_state = self.store_sched[treeiter][1]
        t_id = self.store_sched[treeiter][0]
        new_state = not current_state
        self.store_sched[treeiter][1] = new_state
        
        import subprocess
        cmd = "enable" if new_state else "disable"
        subprocess.run(["systemctl", "--user", cmd, "--now", f"{t_id}.timer"])
        subprocess.run(["systemctl", "--user", "daemon-reload"])

    def on_sched_selection_changed(self, selection):
        model, paths = selection.get_selected_rows()
        self.current_sched_paths = paths
        self.btn_sched_run.set_sensitive(len(paths) > 0)
        self.btn_sched_edit.set_sensitive(len(paths) == 1)
        self.btn_sched_rem.set_sensitive(len(paths) > 0)

    def on_sched_run(self, widget):
        if not getattr(self, 'current_sched_paths', []): return
        import subprocess
        for path in self.current_sched_paths:
            treeiter = self.store_sched.get_iter(path)
            t_id = self.store_sched[treeiter][0]
            # Servisi manuel tetikle
            subprocess.Popen(["systemctl", "--user", "start", f"{t_id}.service"])

    def on_sched_add(self, widget):
        dialog = ScheduleDialog(self, _("Yeni Görev"))
        while True:
            if dialog.run() == Gtk.ResponseType.OK:
                if self._save_dialog_to_sched(dialog): break
            else: break
        dialog.destroy()

    def on_sched_edit(self, widget):
        if not getattr(self, 'current_sched_paths', []): return
        path = self.current_sched_paths[0]
        treeiter = self.store_sched.get_iter(path)
        task = {
            'id': self.store_sched[treeiter][0],
            'name': self.store_sched[treeiter][2],
            'cmd': self.store_sched[treeiter][5],
            'type': self.store_sched[treeiter][6],
            'val_int': int(self.store_sched[treeiter][7]) if self.store_sched[treeiter][6] == 'interval' else 1,
            'val_unit': self.store_sched[treeiter][8] if self.store_sched[treeiter][6] == 'interval' else 'min',
            'val_cal': self.store_sched[treeiter][7] if self.store_sched[treeiter][6] == 'calendar' else '',
            'val_delay': int(self.store_sched[treeiter][7]) if self.store_sched[treeiter][6] in ['boot', 'login'] else 0
        }
        dialog = ScheduleDialog(self, _("Görevi Düzenle"), task)
        while True:
            if dialog.run() == Gtk.ResponseType.OK:
                if self._save_dialog_to_sched(dialog, task_id=task['id']): break
            else: break
        dialog.destroy()

    def _save_dialog_to_sched(self, dialog, task_id=None):
        import os
        name = dialog.entry_name.get_text().strip()
        is_code = dialog.cmd_source.is_code_mode()
        cmd = dialog.cmd_source.get_command_text()

        if not name and cmd:
            name = "Ozel Kod" if is_code else os.path.splitext(os.path.basename(cmd.split()[0]))[0].title()
            dialog.entry_name.set_text(name)

        if not name or not cmd:
            err = Gtk.MessageDialog(transient_for=dialog, flags=0, message_type=Gtk.MessageType.ERROR, buttons=Gtk.ButtonsType.OK, text=_("Eksik Bilgi!"))
            err.format_secondary_text(_("Lütfen görev adını ve çalıştırılacak komutu boş bırakmayınız."))
            err.run()
            err.destroy()
            return False

        t_type = dialog.combo_type.get_active_id()
        if not task_id:
            import uuid
            task_id = "gsam-" + str(uuid.uuid4())[:8]

        if is_code:
            cmd = self.save_custom_script(f"{task_id}.desktop", cmd)

        if dialog.switch_term.get_active() and not cmd.startswith("gnome-terminal"):
            cmd = f"gnome-terminal -- {cmd}"

        v1, v2 = "", ""
        if t_type == 'interval':
            v1 = str(int(dialog.spin_int.get_value()))
            v2 = dialog.combo_int_unit.get_active_id()
            t_desc = f"{_('Her')} {v1} {dialog.combo_int_unit.get_active_text()}"
        elif t_type == 'calendar':
            v1 = dialog.get_cal_string().strip()
            t_desc = f"{_('Takvim:')} {v1}"
        elif t_type == 'boot':
            v1 = str(int(dialog.spin_boot.get_value()))
            t_desc = f"Sistem açılışında ({v1}s)"
        elif t_type == 'login':
            v1 = str(int(dialog.spin_login.get_value()))
            t_desc = f"Oturum açıldığında ({v1}s)"
            
        self._write_systemd_files(task_id, name, cmd, t_type, v1, v2)
        import subprocess
        subprocess.run(["systemctl", "--user", "daemon-reload"])
        res = subprocess.run(["systemctl", "--user", "enable", "--now", f"{task_id}.timer"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if res.returncode != 0:
            err_msg = res.stderr.strip() or _("Geçersiz zamanlayıcı ayarı.")
            err_dialog = Gtk.MessageDialog(transient_for=self, flags=0, message_type=Gtk.MessageType.ERROR,
                                           buttons=Gtk.ButtonsType.OK, text=_("Görev Başlatılamadı"))
            err_dialog.format_secondary_text(err_msg)
            err_dialog.run()
            err_dialog.destroy()
            
            # Geri al (sil)
            import os
            sf = os.path.join(SYSTEMD_USER_DIR, f"{task_id}.service")
            tf = os.path.join(SYSTEMD_USER_DIR, f"{task_id}.timer")
            if os.path.exists(sf): os.remove(sf)
            if os.path.exists(tf): os.remove(tf)
            subprocess.run(["systemctl", "--user", "daemon-reload"])
            
            return False
            
        self.load_sched_tasks()
        return True

    def _default_systemd_activator(self, task_id, t_type="", v1="", keep_enabled=True):
        if t_type == "calendar":
            ok, msg = validate_calendar_spec(v1)
            if not ok:
                return False, msg
        # Import X11 and Wayland session variables into systemd --user so GUI/terminal tasks work on both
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
            else:
                run_cmd = f"{term} -e {shlex.quote(raw_cmd)}"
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
        import configparser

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

    def on_sched_rem(self, widget):
        if not getattr(self, 'current_sched_paths', []): return
        dialog = Gtk.MessageDialog(transient_for=self, flags=0, message_type=Gtk.MessageType.QUESTION, buttons=Gtk.ButtonsType.YES_NO, text=_("Seçili görevleri silmek istiyor musunuz?"))
        if dialog.run() == Gtk.ResponseType.YES:
            import subprocess, os
            for path in self.current_sched_paths:
                treeiter = self.store_sched.get_iter(path)
                t_id = self.store_sched[treeiter][0]
                subprocess.run(["systemctl", "--user", "disable", "--now", f"{t_id}.timer"])
                sf = os.path.join(SYSTEMD_USER_DIR, f"{t_id}.service")
                tf = os.path.join(SYSTEMD_USER_DIR, f"{t_id}.timer")
                if os.path.exists(sf): os.remove(sf)
                if os.path.exists(tf): os.remove(tf)
            subprocess.run(["systemctl", "--user", "daemon-reload"])
            self.load_sched_tasks()
        dialog.destroy()

    def load_sched_tasks(self):
        if not hasattr(self, 'store_sched'): return
        self.store_sched.clear()
        import os
        if not os.path.exists(SYSTEMD_USER_DIR): return
        
        import subprocess, configparser, glob, shlex
        
        # Batch fetch active states
        active_states = {}
        show_res = subprocess.run(["systemctl", "--user", "show", "-p", "Id,ActiveState", "gsam-*.timer"], stdout=subprocess.PIPE, text=True)
        current_id = None
        for line in show_res.stdout.splitlines():
            if line.startswith("Id="): current_id = line.split("=", 1)[1].strip()
            elif line.startswith("ActiveState=") and current_id:
                active_states[current_id] = (line.split("=", 1)[1].strip() == "active")
        
        # Batch fetch next runs
        next_runs = {}
        timer_res = subprocess.run(["systemctl", "--user", "list-timers", "--all", "--no-pager"], stdout=subprocess.PIPE, text=True)
        for line in timer_res.stdout.splitlines():
            if "gsam-" in line and ".timer" in line:
                parts = line.strip().split()
                if len(parts) >= 2 and parts[0] != "-":
                    # NEXT usually spans 2-3 tokens, we can just grab up to the unit name
                    # Let's find the .timer unit name index
                    timer_name = [p for p in parts if p.endswith(".timer") and p.startswith("gsam-")]
                    if timer_name:
                        t_name = timer_name[0]
                        # Just grab date and time
                        next_runs[t_name] = f"{parts[0]} {parts[1]}"
        
        for tf in glob.glob(os.path.join(SYSTEMD_USER_DIR, "gsam-*.timer")):
            t_id = os.path.basename(tf).replace(".timer", "")
            sf = os.path.join(SYSTEMD_USER_DIR, f"{t_id}.service")
            if not os.path.exists(sf): continue
            
            c = configparser.ConfigParser(strict=False)
            try: c.read(tf)
            except: pass
            
            s = configparser.ConfigParser(strict=False)
            try: s.read(sf)
            except: pass
            
            name = s.get("Unit", "Description", fallback=t_id).replace("GSAM Görev: ", "")
            enabled = active_states.get(f"{t_id}.timer", False)
            
            cmd = ""
            with open(sf, "r") as s_file:
                for line in s_file:
                    if line.startswith("ExecStart="):
                        cmd_full = line.split("=", 1)[1].strip()
                        import shlex
                        parts = shlex.split(cmd_full)
                        if len(parts) >= 4:
                            cmd = parts[3]
            
            t_type, v1, v2, t_desc = "", "", "", "Bilinmiyor"
            if c.has_option("Timer", "OnUnitActiveSec"):
                t_type = "interval"
                v = c.get("Timer", "OnUnitActiveSec")
                v1, v2 = "".join(filter(str.isdigit, v)), "".join(filter(str.isalpha, v))
                t_desc = f"{_('Her')} {v1} {v2}"
            elif c.has_option("Timer", "OnCalendar"):
                t_type = "calendar"
                v1 = c.get("Timer", "OnCalendar")
                t_desc = f"{_('Takvim:')} {v1}"
            elif c.has_option("Timer", "OnBootSec"):
                t_type = "boot"
                v1 = c.get("Timer", "OnBootSec").replace("s", "")
                t_desc = f"Boot ({v1}s)"
            elif c.has_option("Timer", "OnStartupSec"):
                t_type = "login"
                v1 = c.get("Timer", "OnStartupSec").replace("s", "")
                t_desc = f"Login ({v1}s)"
                
            next_run = "-"
            timer_res = subprocess.run(["systemctl", "--user", "list-timers", "--all", f"{t_id}.timer"], stdout=subprocess.PIPE, text=True)
            for line in timer_res.stdout.split("\n"):
                if f"{t_id}.timer" in line:
                    parts = line.split(f"{t_id}.timer")
                    left_part = parts[0].strip()
                    if left_part.startswith("-"): next_run = "-"
                    else: 
                        import shlex
                        time_parts = shlex.split(left_part)
                        if len(time_parts) >= 3:
                            next_run = " ".join(time_parts[:3])
                    break
            
            self.store_sched.append([t_id, enabled, name, t_desc, next_run, cmd, t_type, v1, v2])

if __name__ == "__main__":

    app = AutostartManager()
    import sys
    if "--tray" in sys.argv:
        if not app.indicator: app.show_all()
    else: app.show_all()
    Gtk.main()
