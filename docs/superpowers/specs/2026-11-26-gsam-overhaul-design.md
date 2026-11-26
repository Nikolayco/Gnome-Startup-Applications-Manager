# GNOME Startup Applications Manager — GTK 4 + Libadwaita Overhaul Design Spec

**Date:** 2026-11-26
**Status:** Approved (user requested full bugfix + enhancements and explicitly chose GTK 4: "tüm hataları düzelt ve geliştir" + "gtk4 daha iyi olacaksa ona geçir")

## 1. Intent & Why

GNOME Startup Applications Manager (`baslangic-yoneticisi.py`) combines XDG startup application management (`~/.config/autostart` and `/etc/xdg/autostart`) with a `systemd --user` task scheduler in a zero-PyPI-dependency Python desktop application supporting Turkish, English, Russian, and Bulgarian.

On modern GNOME (GNOME 42–48+), migrating from GTK 3 (`Gtk.TreeView` deprecated, legacy light-only theme chrome) to **GTK 4 + Libadwaita (`Adw 1`)** delivers native GNOME look-and-feel, automatic dark/light theme synchronization, single-instance `Adw.Application` activation, `Adw.ToastOverlay` feedback, and modern boxed-list rows—while keeping full System Tray support via an isolated `AyatanaAppIndicator3` helper subprocess (`--tray-helper`) so `libgtk-3` and `libgtk-4` never collide in the same process.

Alongside the GTK 4 + Libadwaita migration, this overhaul fixes all root-cause defects identified during the audit and finishes incomplete features (such as the Logs page).

## 2. Goals, Non-Goals, and Anti-Goals

### Goals
1. **Accurate Date-Time Versioning & CLI:**
   - Compute `VERSION` (`vYYMMDD.HHMMSS`) across all runtime repository paths (`baslangic-yoneticisi.py`, `baslangic-yoneticisi.desktop`, `install.sh`, `uninstall.sh`, `locale/`).
   - Handle `--version`/`-v`, `--help`/`-h`, and `--unwrap-autostart` before loading GTK so CLI invocations work fast and headlessly.
   - Make `install.sh` directory-independent (`SCRIPT_DIR`) and obtain `VER` directly via `python3 "$SCRIPT_DIR/baslangic-yoneticisi.py" --version`.
2. **Standards-Compliant, Non-Destructive `.desktop` Engine:**
   - Parse only `[Desktop Entry]` (stop before `[Desktop Action ...]`), support localized `Name[<lang>]=` and `Comment[<lang>]=`, preserve dotted reverse-DNS themed icons (`org.gnome.*`) and file-path icons (`/path/to/icon.png`), and retain extra XDG keys (`OnlyShowIn`, `NotShowIn`, `Path`, `StartupNotify`).
   - Implement in-place `toggle_desktop_entry()` so toggling a system or foreign `.desktop` entry updates only `Hidden=` and `X-GNOME-Autostart-enabled=` without destroying `AutostartCondition`/`X-GNOME-Autostart-Phase` or wrapping system daemons in `runner.py`.
   - Prevent filename collisions when adding entries (`generate_unique_desktop_filename`), distinguish "Reset User Override" vs "Delete System File (`pkexec`)" when removing system entries, and clean up orphan `.sh`/`.pid`/`.log` artifacts.
   - Unwrap `X-GSAM-Cmd` entries on `uninstall.sh` (`--unwrap-autostart`) so user-added startup apps continue launching natively after GSAM is uninstalled.
3. **Reliable Process & Wayland-Safe Terminal Runtime:**
   - `runner.py`: timestamped bounded log headers/footers, graceful `SIGTERM` -> 2s wait -> `SIGKILL` to process group, `finally` PID cleanup verifying own PID.
   - `minimize_wrapper.sh`: always updated on startup, skips on Wayland or when `xdotool` is absent, runs X11 minimize loop asynchronously in background, executes `"$@"` directly (`exec "$@"`, no `eval`).
   - Recursive descendant process-tree CPU/RAM aggregation (`compute_tree_usage`) and exact executable/script matching (`find_running_app_pid`, `stop_app_process`), eliminating `pkill -9 -f` substring kills.
   - Broad terminal emulator support (`gnome-terminal`, `ptyxis`, `kgx`, `xfce4-terminal`, `x-terminal-emulator`, `xterm`).
4. **Flawless `systemd --user` Scheduler:**
   - Pair `OnActiveSec=` with `OnUnitActiveSec=` on interval timers so newly created and rebooted timers actually fire.
   - Escape `%` as `%%` in systemd unit `Description=` and `ExecStart=` (and unescape on read) so commands like `date +%F` work.
   - Validate `OnCalendar=` via `systemd-analyze calendar` and back up/restore existing `.service`/`.timer` files on failure instead of deleting the user's task.
   - Add weekday toggle buttons (`Mon..Sun`) to `ScheduleDialog` Easy Calendar mode and auto-detect Easy vs Advanced expressions on edit.
   - Batch timer active-state and next-elapse queries into a single `systemctl --user show` subprocess call.
5. **GTK 4 + Libadwaita UI, Isolated Tray Helper, Logs Page & Full i18n:**
   - Single-instance `Adw.Application` (`io.github.nikolayco.StartupManager`) + `Adw.ApplicationWindow` + `Adw.ToastOverlay`.
   - Complete the **Logs (`Kayıtlar`)** page (viewing `.log` files + `journalctl --user` unit logs, Refresh, Clear) and "View Logs" context-menu action.
   - Multi-select Start, Stop, and Delete; search across Name, Command, and Comment; `Ctrl+F` and Scheduler shortcuts; guard `Delete` key when focus is in an editable text widget.
   - Isolated `--tray-helper` subprocess (`Gtk 3.0` + `AyatanaAppIndicator3`/`AppIndicator3`), fixing `--tray` invisible launch, `restore_from_tray` with `tray_always_visible`, Quick Launch execution via `launch_app_entry`, and adding "Start in System Tray on Login" (`gsam-tray.desktop`).
   - 100% translation coverage across `tr`, `en`, `ru`, `bg` (fixing `_(f"...")` and untranslated literals) and fixing `README.tr.md` encoding typos.

### Non-Goals
- External PyPI packages (must remain 100% Python stdlib + system PyGObject).

### Anti-Goals
- Never use `pkill -9 -f <substring>` on user processes.
- Never load `Gtk 3.0` and `Gtk 4.0` in the same Python process.
- Never corrupt system autostart entries or break user autostart entries upon uninstallation.

## 3. Approaches Considered

1. **Single self-contained `baslangic-yoneticisi.py` running GTK 4 + Libadwaita (`Adw 1`), pure-Python testable core, and `--tray-helper` subprocess mode for `AyatanaAppIndicator3` (Selected):**
   - *Pros:* Native GNOME 48 UI + dark mode, keeps single-file installation (`~/.local/bin/baslangic-yoneticisi`), keeps full system tray functionality without GTK3/GTK4 process conflict, keeps headless `unittest` compatibility via `stub_gi.py`.
   - *Cons:* Requires clean stdin/stdout JSON-line IPC (~60 lines) between main GTK 4 process and `--tray-helper`.
2. **Stay on GTK 3:**
   - *Pros:* Direct in-process `AyatanaAppIndicator3`.
   - *Cons:* Legacy appearance on GNOME 42–48, no automatic dark mode or Libadwaita widgets, relies on deprecated `Gtk.TreeView`.
3. **GTK 4 without System Tray:**
   - *Pros:* Simpler.
   - *Cons:* Regresses an advertised feature (System Tray & Quick Launch).

## 4. Constraints
- Python >= 3.8, `Gtk 4.0`, `Adw 1` (`gir1.2-gtk-4.0`, `gir1.2-adw-1`), optional `gir1.2-ayatanaappindicator3-0.1`, `systemd`.
- Backward-compatible unit test surface (`AutostartManager`, `CommandSourceEditor._clean_exec_command`, `encode_desktop_value`, `decode_desktop_value`).
