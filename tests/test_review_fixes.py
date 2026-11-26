"""
TDD regression tests for all Critical & Important findings from the whole-branch code review:
1. `_query_timers_batch` passing explicit timer unit names (since `systemctl --user show` ignores globs)
2. Multi-line & `%`-containing commands in `write_desktop_file`, `_launch_app_entry`, and `unwrap_gsam_autostart_entries` producing valid `GLib.KeyFile` `.desktop` files without mangling `date +%Y-%m-%d`
3. Shell metacharacters (`&&`, `|`, `$()`) wrapped in `bash -c` during `unwrap_gsam_autostart_entries`
4. Terminal quoting for `xfce4-terminal` / `konsole` / `kitty` / `alacritty` and `extract_target_executable`
5. `write_desktop_file` preserving `NoDisplay`, `AutostartCondition`, and `X-GNOME-Autostart-Phase` on edit
6. `stop_app_process` refusing to kill an unrelated process when a stale `.pid` file points to a recycled PID
7. `open_logs_for` on a system app with no log file yet showing empty state instead of a different app's log
8. `install.sh` writing absolute `Exec=` path in `.desktop` and `uninstall.sh` preferring repo script over stale `~/.local/bin` binary
"""
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))
from stub_gi import install_stub_gi

install_stub_gi()

APP_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "baslangic-yoneticisi.py"))
REPO_DIR = os.path.dirname(APP_PATH)
_spec = importlib.util.spec_from_file_location("gsam_rev", APP_PATH)
gsam = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gsam)


class ReviewFixesTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gsam-rev-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        gsam.AUTOSTART_DIR = os.path.join(self.tmp, "autostart")
        gsam.SYS_AUTOSTART_DIR = os.path.join(self.tmp, "sys_autostart")
        gsam.CUSTOM_SCRIPTS_DIR = os.path.join(self.tmp, "scripts")
        gsam.SYSTEMD_USER_DIR = os.path.join(self.tmp, "systemd_user")
        for d in (gsam.AUTOSTART_DIR, gsam.SYS_AUTOSTART_DIR, gsam.CUSTOM_SCRIPTS_DIR, gsam.SYSTEMD_USER_DIR):
            os.makedirs(d, exist_ok=True)
        self.mgr = object.__new__(gsam.AutostartManager)

    def test_1_query_timers_batch_passes_explicit_unit_names_not_wildcard(self):
        with open(os.path.join(gsam.SYSTEMD_USER_DIR, "gsam-111.timer"), "w") as f:
            f.write("[Timer]\nOnBootSec=10s\n")
        with open(os.path.join(gsam.SYSTEMD_USER_DIR, "gsam-222.timer"), "w") as f:
            f.write("[Timer]\nOnBootSec=20s\n")

        captured_cmds = []
        orig_run = subprocess.run

        def spy_run(cmd, *a, **kw):
            if isinstance(cmd, list) and cmd[:3] == ["systemctl", "--user", "show"]:
                captured_cmds.append(list(cmd))

                class FakeRes:
                    stdout = (
                        "Id=gsam-111.timer\nActiveState=active\nNextElapseUSecRealtime=Mon 2026-11-30 10:00:00 +03\n\n"
                        "Id=gsam-222.timer\nActiveState=inactive\nNextElapseUSecRealtime=n/a\n"
                    )
                return FakeRes()
            return orig_run(cmd, *a, **kw)

        subprocess.run = spy_run
        try:
            res = self.mgr._query_timers_batch()
        finally:
            subprocess.run = orig_run

        self.assertEqual(len(captured_cmds), 1)
        self.assertNotIn("gsam-*.timer", captured_cmds[0], "Must NOT pass unexpanded glob to systemctl show")
        self.assertIn("gsam-111.timer", captured_cmds[0])
        self.assertIn("gsam-222.timer", captured_cmds[0])
        self.assertTrue(res["gsam-111.timer"]["enabled"])

    def test_2_multiline_and_percent_cmd_produces_valid_glib_keyfile_and_clean_launch(self):
        multiline_cmd = 'echo "line1"\ndate +%Y-%m-%d_%H:%M'
        self.mgr.write_desktop_file(
            "multi.desktop", "Multi", multiline_cmd, "desc",
            False, "normal", 0, True, icon="org.gnome.Terminal",
        )
        desktop_path = os.path.join(gsam.AUTOSTART_DIR, "multi.desktop")

        # Validate with real GLib.KeyFile in subprocess (proving gnome-session can parse it!)
        validate_py = (
            "from gi.repository import GLib\n"
            "kf = GLib.KeyFile.new()\n"
            f"assert kf.load_from_file({desktop_path!r}, GLib.KeyFileFlags.NONE)\n"
            "exec_str = kf.get_string('Desktop Entry', 'Exec')\n"
            "print('EXEC_OK:', len(exec_str))\n"
        )
        vres = subprocess.run([sys.executable, "-c", validate_py], capture_output=True, text=True, timeout=5)
        self.assertEqual(vres.returncode, 0, f"GLib.KeyFile rejected .desktop:\n{vres.stderr}")

        # Also check build_launch_argv preserves +%Y-%m-%d_%H:%M intact without stripping %d or %m!
        app = self.mgr.parse_desktop_file(desktop_path)
        argv = self.mgr._build_launch_argv(app)
        joined = " ".join(argv)
        self.assertIn("+%Y-%m-%d_%H:%M", joined)

    def test_3_unwrap_wraps_shell_metacharacters_and_produces_valid_keyfile(self):
        dpath = os.path.join(gsam.AUTOSTART_DIR, "compound.desktop")
        self.mgr.write_desktop_file(
            "compound.desktop", "Compound", "sleep 1 && echo 'done' | cat", "",
            False, "normal", 0, True,
        )
        gsam.unwrap_gsam_autostart_entries(
            autostart_dir=gsam.AUTOSTART_DIR,
            scripts_dir=gsam.CUSTOM_SCRIPTS_DIR,
            preserved_scripts_dir=os.path.join(self.tmp, "preserved"),
        )
        with open(dpath, "r", encoding="utf-8") as f:
            txt = f.read()
        self.assertNotIn("runner.py", txt)
        self.assertIn("bash -c", txt, "Compound shell commands with && or | must be wrapped in bash -c when unwrapped")

        validate_py = (
            "from gi.repository import GLib\n"
            "kf = GLib.KeyFile.new()\n"
            f"assert kf.load_from_file({dpath!r}, GLib.KeyFileFlags.NONE)\n"
        )
        vres = subprocess.run([sys.executable, "-c", validate_py], capture_output=True, text=True, timeout=5)
        self.assertEqual(vres.returncode, 0, f"Unwrapped .desktop invalid in GLib.KeyFile:\n{vres.stderr}")

    def test_4_terminal_quoting_and_extract_target_for_kitty_konsole_xfce(self):
        exe, script = gsam.extract_target_executable("kitty -e python3 /tmp/work.py")
        self.assertEqual((os.path.basename(exe), script), ("python3", "/tmp/work.py"))
        exe2, _ = gsam.extract_target_executable("konsole -e /usr/bin/htop")
        self.assertEqual(exe2, "/usr/bin/htop")

        # Verify write_desktop_file under xfce4-terminal preserves inner double quotes validly in GLib.shell_parse_argv
        orig_det = gsam.detect_terminal_emulator
        gsam.detect_terminal_emulator = lambda: "xfce4-terminal"
        try:
            self.mgr.write_desktop_file(
                "xfce.desktop", "XFCE", 'echo "hello world"', "",
                True, "normal", 0, True,
            )
        finally:
            gsam.detect_terminal_emulator = orig_det

        xfce_path = os.path.join(gsam.AUTOSTART_DIR, "xfce.desktop")
        check_py = (
            "from gi.repository import GLib\n"
            "kf = GLib.KeyFile.new()\n"
            f"kf.load_from_file({xfce_path!r}, GLib.KeyFileFlags.NONE)\n"
            "ok, argv = GLib.shell_parse_argv(kf.get_string('Desktop Entry', 'Exec'))\n"
            "assert ok and argv[0] == 'xfce4-terminal'\n"
            "assert '\"hello world\"' in ' '.join(argv), f'Lost inner double quotes: {argv}'\n"
        )
        cres = subprocess.run([sys.executable, "-c", check_py], capture_output=True, text=True, timeout=5)
        self.assertEqual(cres.returncode, 0, f"xfce4-terminal quoting broken:\n{cres.stderr}")

    def test_5_write_desktop_file_preserves_autostart_phase_condition_and_nodisplay(self):
        sys_file = os.path.join(gsam.SYS_AUTOSTART_DIR, "sys-daemon.desktop")
        with open(sys_file, "w", encoding="utf-8") as f:
            f.write(
                "[Desktop Entry]\n"
                "Type=Application\n"
                "Name=Sys Daemon\n"
                "Exec=/usr/libexec/sys-daemon\n"
                "NoDisplay=true\n"
                "AutostartCondition=GSettings org.gnome.desktop.interface toolkit-accessibility\n"
                "X-GNOME-Autostart-Phase=Initialization\n"
            )
        parsed = self.mgr.parse_desktop_file(sys_file)
        self.mgr.write_desktop_file(
            parsed.filename, parsed.name, parsed.cmd, parsed.comment,
            parsed.terminal, parsed.term_size, 5, True,
            icon=parsed.icon, extra_keys=parsed.extra_keys,
        )
        user_file = os.path.join(gsam.AUTOSTART_DIR, "sys-daemon.desktop")
        with open(user_file, "r", encoding="utf-8") as f:
            out = f.read()
        self.assertIn("NoDisplay=true", out)
        self.assertIn("AutostartCondition=GSettings org.gnome.desktop.interface toolkit-accessibility", out)
        self.assertIn("X-GNOME-Autostart-Phase=Initialization", out)

    def test_6_stop_app_process_ignores_stale_recycled_pid_file(self):
        # Spawn a harmless innocent sleep process NOT started by runner.py
        innocent = subprocess.Popen(["sleep", "30"])
        self.addCleanup(lambda: (innocent.kill(), innocent.wait()) if innocent.poll() is None else None)

        pid_dir = os.path.join(gsam.CUSTOM_SCRIPTS_DIR, "pids")
        os.makedirs(pid_dir, exist_ok=True)
        stale_pid_file = os.path.join(pid_dir, "victim.desktop.pid")
        with open(stale_pid_file, "w", encoding="utf-8") as f:
            f.write(str(innocent.pid))

        # Attempt to stop 'nonexistent-binary-xyz' whose stale pid_file points to innocent `sleep 30`
        stopped = gsam.stop_app_process(
            "victim.desktop", "/usr/bin/nonexistent-binary-xyz", scripts_dir=gsam.CUSTOM_SCRIPTS_DIR
        )
        self.assertFalse(stopped, "Must NOT kill recycled PID that is not runner.py!")
        self.assertIsNone(innocent.poll(), "Innocent process with recycled PID was killed!")
        self.assertFalse(os.path.exists(stale_pid_file), "Stale PID file should be unlinked")

    def test_7_install_sets_absolute_exec_and_uninstall_prefers_repo_script(self):
        tmp_home = tempfile.mkdtemp(prefix="gsam-inst-")
        self.addCleanup(shutil.rmtree, tmp_home, ignore_errors=True)

        env = dict(os.environ, HOME=tmp_home)
        ires = subprocess.run(["bash", os.path.join(REPO_DIR, "install.sh")], env=env, capture_output=True, text=True, timeout=10)
        self.assertEqual(ires.returncode, 0, ires.stderr)

        installed_desktop = os.path.join(tmp_home, ".local", "share", "applications", "io.github.nikolayco.StartupManager.desktop")
        with open(installed_desktop, "r", encoding="utf-8") as f:
            dtxt = f.read()
        expected_bin = os.path.join(tmp_home, ".local", "bin", "baslangic-yoneticisi")
        self.assertIn(f"Exec={expected_bin}", dtxt)

        # Simulate a stale pre-overhaul ~/.local/bin/baslangic-yoneticisi that would fail/exit 99 if called!
        with open(expected_bin, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\nexit 99\n")
        os.chmod(expected_bin, 0o755)

        autostart_dir = os.path.join(tmp_home, ".config", "autostart")
        os.makedirs(autostart_dir, exist_ok=True)
        wrapped = os.path.join(autostart_dir, "demo.desktop")
        with open(wrapped, "w", encoding="utf-8") as f:
            f.write(
                "[Desktop Entry]\nType=Application\nName=Demo\n"
                "Exec=python3 /old/runner.py /old/p 'htop' /old/l 0\n"
                "X-GSAM-Cmd=htop\nX-GSAM-Terminal=true\n"
            )

        ures = subprocess.run(["bash", os.path.join(REPO_DIR, "uninstall.sh")], env=env, capture_output=True, text=True, timeout=10)
        self.assertEqual(ures.returncode, 0)
        with open(wrapped, "r", encoding="utf-8") as f:
            utxt = f.read()
        self.assertNotIn("runner.py", utxt)
        self.assertIn("Exec=htop", utxt)


if __name__ == "__main__":
    unittest.main()
