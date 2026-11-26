# GNOME Startup Applications Manager (GTK 4 + Libadwaita Overhaul) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Migrate GNOME Startup Applications Manager to GTK 4 + Libadwaita (`Adw 1`), fix every audited bug across versioning, `.desktop` handling, process/terminal tracking, Wayland, `systemd` timers, tray mode, shortcuts, and translations, and complete the Logs viewer page.

**Architecture:** Keep `baslangic-yoneticisi.py` as a single self-contained executable structured in two layers: (1) pure-Python domain functions/methods (versioning, locale, `.desktop` read/write/toggle/unwrap, process-tree inspection/stopping, `systemd` unit generation/validation/batch-querying, log reading) testable headlessly via `tests/stub_gi.py`, and (2) a modern `Adw.Application` / `Adw.ApplicationWindow` GTK 4 + Libadwaita UI with a lightweight `--tray-helper` subprocess mode isolating `Gtk 3.0` + `AyatanaAppIndicator3`.

**Tech Stack:** Python 3.8+ stdlib, PyGObject (`Gtk 4.0`, `Adw 1`, `Gio`, `GLib`, `Gdk`), optional `AyatanaAppIndicator3 0.1` (isolated in `--tray-helper`), `systemd --user`, GNU `gettext` (`msgfmt`), `unittest`.

**Spec:** `docs/superpowers/specs/2026-11-26-gsam-overhaul-design.md`

## Global Constraints

- Zero external PyPI dependencies (Python standard library + system GI bindings only).
- `Gtk 4.0` and `Adw 1` in main UI process; `Gtk 3.0` + `AyatanaAppIndicator3` loaded ONLY inside `--tray-helper` subprocess mode.
- CLI flags `--version` (`-v`), `--help` (`-h`), and `--unwrap-autostart` MUST execute and exit `0` before importing `gi`.
- Preserve existing test API compatibility in `tests/test_desktop_entries.py` (`AutostartManager`, `CommandSourceEditor._clean_exec_command`, `encode_desktop_value`, `decode_desktop_value`, `AUTOSTART_DIR`, `CUSTOM_SCRIPTS_DIR`, `SYS_AUTOSTART_DIR`, `SYSTEMD_USER_DIR`).
- Never execute `pkill -9 -f` with substring matching.
- Every user-visible static string wrapped in `_("...")` must have translations in `locale/{en,ru,bg}/LC_MESSAGES/gnome-startup-manager.po` and compiled `.mo` files.

## Review Focus

1. `.desktop` files containing `[Desktop Action ...]` subsections with their own `Name=` and `Exec=` lines must not overwrite the main `[Desktop Entry]` `Name` or `Exec`.
2. Toggling a system or foreign `.desktop` file must preserve `AutostartCondition=`, `OnlyShowIn=`, `NotShowIn=`, and `X-GNOME-Autostart-Phase=` verbatim without wrapping `Exec=` in `runner.py`.
3. `systemd` scheduled tasks containing `%` characters in commands (e.g., `backup-$(date +%Y-%m-%d).tar.gz`) must escape `%` to `%%` in `.service` files and round-trip back to single `%` when edited in the UI.
4. Editing an existing scheduled task with an invalid `OnCalendar=` expression must roll back to the previous working `.service` and `.timer` files rather than deleting them.
5. Uninstalling GSAM (`--unwrap-autostart` / `uninstall.sh`) must restore `X-GSAM-Cmd` user `.desktop` entries (including inline scripts) to standalone playable `Exec=` lines so user startup items do not break after `runner.py` is deleted.

---

### Task 1: Date-Time Version Engine, Pre-GI CLI Flags, Locale Detection & Install/Uninstall Safety

**Files:**
- Modify: `baslangic-yoneticisi.py`
- Modify: `install.sh`
- Modify: `uninstall.sh`
- Modify: `tests/stub_gi.py`
- Create: `tests/test_version_and_cli.py`

**Interfaces:**
- Produces: `compute_version(repo_dir=None, script_path=None) -> str`, `detect_language(env=None) -> str`, `unwrap_gsam_autostart_entries(autostart_dir=None, scripts_dir=None) -> int`, CLI flags `--version`, `--help`, `--unwrap-autostart`

- [ ] **Step 1: Write failing tests in `tests/test_version_and_cli.py`**
  Test `compute_version` tracking non-script runtime files (`locale/`, `install.sh`), `detect_language` with `LC_ALL`/`LANGUAGE`/`tr.UTF-8`, `--version` and `--help` subprocess output, and `unwrap_gsam_autostart_entries` restoring plain `Exec=` and preserving inline scripts when `scripts_dir` is removed.
- [ ] **Step 2: Run tests to verify RED**
  Run: `python3 -m unittest tests/test_version_and_cli.py -v`
  Expected: FAIL (missing `compute_version`, `detect_language`, `unwrap_gsam_autostart_entries`, and `--version` flag).
- [ ] **Step 3: Implement `compute_version`, `detect_language`, `unwrap_gsam_autostart_entries`, pre-GI CLI handling, and update `stub_gi.py`, `install.sh`, `uninstall.sh`**
- [ ] **Step 4: Run tests to verify GREEN**
  Run: `python3 -m unittest discover -s tests -v`
  Expected: PASS.
- [ ] **Step 5: Commit**
  `git commit -m "feat: harden version engine, CLI flags, locale detection, and safe uninstall"`

---

### Task 2: XDG `.desktop` Engine — Section-Aware Parser, Icons, Non-Destructive Toggle & Collision-Safe Filenames

**Files:**
- Modify: `baslangic-yoneticisi.py`
- Modify: `tests/test_desktop_entries.py`

**Interfaces:**
- Produces: `AutostartManager.parse_desktop_file(path) -> AutostartApp`, `AutostartManager.toggle_desktop_entry(filename, enabled) -> str`, `AutostartManager.write_desktop_file(...)`, `generate_unique_desktop_filename(name, autostart_dir=None, sys_autostart_dir=None) -> str`, `cleanup_entry_artifacts(identifier, cmd="", scripts_dir=None)`

- [ ] **Step 1: Write failing tests in `tests/test_desktop_entries.py`**
  Test `[Desktop Action ...]` isolation, localized `Name[tr]=`/`Comment[tr]=`, dotted icon names (`org.gnome.Calendar`) & file icon paths, `toggle_desktop_entry` preserving `AutostartCondition`/`OnlyShowIn` without `runner.py` wrapping, `generate_unique_desktop_filename` avoiding collisions/dotfiles, and `cleanup_entry_artifacts`.
- [ ] **Step 2: Run tests to verify RED**
  Run: `python3 -m unittest tests/test_desktop_entries.py -v`
  Expected: FAIL.
- [ ] **Step 3: Implement section-aware `.desktop` parsing, icon preservation, `toggle_desktop_entry`, `generate_unique_desktop_filename`, and `cleanup_entry_artifacts`**
- [ ] **Step 4: Run tests to verify GREEN**
  Run: `python3 -m unittest discover -s tests -v`
  Expected: PASS.
- [ ] **Step 5: Commit**
  `git commit -m "fix: preserve desktop actions, icons, and system keys on toggle/edit"`

---

### Task 3: Process & Terminal Runtime — Graceful `runner.py`, Wayland-Safe `minimize_wrapper.sh` & Full Tree Metrics

**Files:**
- Modify: `baslangic-yoneticisi.py`
- Create: `tests/test_process_and_runner.py`

**Interfaces:**
- Produces: `parse_ps_table(ps_output) -> tuple[dict, dict]`, `compute_tree_usage(root_pid, procs_by_pid, children_by_ppid) -> str`, `extract_target_executable(cmd) -> tuple[str, str | None]`, `find_running_app_pid(filename, cmd, procs_by_pid, scripts_dir=None, self_pid=None) -> str | None`, `stop_app_process(filename, cmd, procs_by_pid=None, scripts_dir=None) -> bool`, `detect_terminal_emulator() -> str`, updated `RUNNER_PY_SOURCE` and `MINIMIZE_WRAPPER_SH_SOURCE`.

- [ ] **Step 1: Write failing tests in `tests/test_process_and_runner.py`**
  Test multi-generation grandchild CPU/RAM summation in `compute_tree_usage`, exact token matching (no substring false positives like `sync` matching `--async`), `RUNNER_PY_SOURCE` graceful `SIGTERM` handling + PID file cleanup + log file output in real subprocess execution, and `MINIMIZE_WRAPPER_SH_SOURCE` skipping delay under `XDG_SESSION_TYPE=wayland` while preserving quoted args without `eval`.
- [ ] **Step 2: Run tests to verify RED**
  Run: `python3 -m unittest tests/test_process_and_runner.py -v`
  Expected: FAIL.
- [ ] **Step 3: Implement process-tree functions, safe stop logic, `detect_terminal_emulator`, `RUNNER_PY_SOURCE`, and `MINIMIZE_WRAPPER_SH_SOURCE`**
- [ ] **Step 4: Run tests to verify GREEN**
  Run: `python3 -m unittest discover -s tests -v`
  Expected: PASS.
- [ ] **Step 5: Commit**
  `git commit -m "fix: recursive process tree usage, safe stopping, and Wayland-safe runner"`

---

### Task 4: `systemd --user` Scheduler Engine — `OnActiveSec`, `%` Escaping, Validation, Rollback & Batch Query

**Files:**
- Modify: `baslangic-yoneticisi.py`
- Create: `tests/test_scheduler.py`

**Interfaces:**
- Produces: `escape_systemd_specifiers(text) -> str`, `unescape_systemd_specifiers(text) -> str`, `parse_calendar_spec_for_ui(spec) -> dict`, `validate_calendar_spec(spec) -> tuple[bool, str]`, `AutostartManager._write_systemd_files(task_id, name, cmd, t_type, v1, v2, is_terminal=False)`, `AutostartManager._parse_systemd_task_files(task_id, tf, sf) -> dict | None`, `parse_systemctl_show_timers(output) -> dict`

- [ ] **Step 1: Write failing tests in `tests/test_scheduler.py`**
  Test `interval` timers emitting both `OnActiveSec=` and `OnUnitActiveSec=`, `%` -> `%%` round-trip for `backup-$(date +%Y-%m-%d).sh`, `parse_calendar_spec_for_ui` handling everyday / weekdays (`Mon,Fri *-*-* 09:30:00`) / specific date / advanced expressions, edit rollback preserving existing `.service`/`.timer` on failure, and `parse_systemctl_show_timers`.
- [ ] **Step 2: Run tests to verify RED**
  Run: `python3 -m unittest tests/test_scheduler.py -v`
  Expected: FAIL.
- [ ] **Step 3: Implement systemd escaping, `OnActiveSec` + `OnUnitActiveSec`, calendar validation & UI parser, atomic rollback on save, and batch timer state parser**
- [ ] **Step 4: Run tests to verify GREEN**
  Run: `python3 -m unittest discover -s tests -v`
  Expected: PASS.
- [ ] **Step 5: Commit**
  `git commit -m "fix: harden systemd scheduler timers, specifier escaping, and edit rollback"`

---

### Task 5: GTK 4 + Libadwaita (`Adw 1`) Application UI, Isolated `--tray-helper` & Logs Page

**Files:**
- Modify: `baslangic-yoneticisi.py`
- Create: `tests/test_gtk4_smoke.py`

**Interfaces:**
- Consumes: All helpers from Tasks 1–4.
- Produces: `GSAMApplication(Adw.Application)`, `AutostartManager(Adw.ApplicationWindow)`, `AppDialog(Gtk.Window)`, `ScheduleDialog(Gtk.Window)`, `CommandSourceEditor`, `run_tray_helper_mode()`.

- [ ] **Step 1: Write failing tests in `tests/test_gtk4_smoke.py`**
  Test `CommandSourceEditor._clean_exec_command`, `read_task_logs` combining `.log` file content and truncation, `set_tray_autostart_enabled(True/False)` writing/removing `gsam-tray.desktop`, `--tray-helper` protocol message formatting, and (when GTK 4 display is available or skipped cleanly if headless) `AutostartManager` widget construction including `page_logs`, `Ctrl+F` binding, and `btn_open` page visibility.
- [ ] **Step 2: Run tests to verify RED**
  Run: `python3 -m unittest tests/test_gtk4_smoke.py -v`
  Expected: FAIL.
- [ ] **Step 3: Implement full GTK 4 + Libadwaita UI (`GSAMApplication`, `AutostartManager`, `AppDialog`, `ScheduleDialog` with weekday toggles, `page_logs`, shortcuts, `--tray-helper` IPC, and `gsam-tray.desktop` setting)**
- [ ] **Step 4: Run tests to verify GREEN**
  Run: `python3 -m unittest discover -s tests -v`
  Expected: PASS.
- [ ] **Step 5: Commit**
  `git commit -m "feat: migrate UI to GTK 4 + Libadwaita with Logs page and isolated tray helper"`

---

### Task 6: Complete Translations (`tr`, `en`, `ru`, `bg`), Documentation & Final Code Review

**Files:**
- Modify: `locale/en/LC_MESSAGES/gnome-startup-manager.po`
- Modify: `locale/en/LC_MESSAGES/gnome-startup-manager.mo`
- Modify: `locale/ru/LC_MESSAGES/gnome-startup-manager.po`
- Modify: `locale/ru/LC_MESSAGES/gnome-startup-manager.mo`
- Modify: `locale/bg/LC_MESSAGES/gnome-startup-manager.po`
- Modify: `locale/bg/LC_MESSAGES/gnome-startup-manager.mo`
- Modify: `baslangic-yoneticisi.desktop`
- Modify: `README.md`
- Modify: `README.tr.md`
- Modify: `README.ru.md`
- Modify: `README.bg.md`
- Modify: `tests/test_desktop_entries.py`

**Interfaces:**
- Consumes: All UI `_("...")` strings from `baslangic-yoneticisi.py`.
- Produces: Compiled `.mo` files passing `msgfmt --check` and `TranslationCoverageTestCase` with 0 missing translations.

- [ ] **Step 1: Run `TranslationCoverageTestCase` to list all new/modified `_("...")` keys (RED)**
  Run: `python3 -m unittest tests.test_desktop_entries.TranslationCoverageTestCase -v`
  Expected: FAIL listing new UI strings from GTK 4 UI & Logs viewer.
- [ ] **Step 2: Update `.po` catalogs (`en`, `ru`, `bg`), compile `.mo` files with `msgfmt --check`, fix `README.tr.md` typos & update all 4 READMEs + `.desktop`**
- [ ] **Step 3: Run full test suite and CLI/GUI smoke checks to verify GREEN**
  Run: `python3 -m unittest discover -s tests -v && python3 baslangic-yoneticisi.py --version && python3 baslangic-yoneticisi.py --help`
  Expected: PASS with 0 errors.
- [ ] **Step 4: Commit**
  `git commit -m "docs(i18n): complete en/ru/bg translations and update READMEs for GTK 4"`
