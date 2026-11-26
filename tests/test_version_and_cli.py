"""
TDD tests for Task 1:
- Multi-file repository date-time version calculation (`compute_version`)
- Pre-GTK CLI flags (`--version`, `--help`, `--unwrap-autostart`)
- Robust locale detection (`detect_language`)
- Non-destructive uninstallation unwrapping (`unwrap_gsam_autostart_entries`)
"""
import datetime
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(__file__))
from stub_gi import install_stub_gi

install_stub_gi()

APP_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "baslangic-yoneticisi.py"))
_spec = importlib.util.spec_from_file_location("gsam_t1", APP_PATH)
gsam = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gsam)


class VersionEngineTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gsam-ver-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_compute_version_reflects_dirty_runtime_file_outside_main_script(self):
        subprocess.run(["git", "init", "-q"], cwd=self.tmp, check=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=self.tmp, check=True)
        subprocess.run(["git", "config", "user.name", "Tester"], cwd=self.tmp, check=True)

        script = os.path.join(self.tmp, "baslangic-yoneticisi.py")
        locale_dir = os.path.join(self.tmp, "locale", "en", "LC_MESSAGES")
        os.makedirs(locale_dir)
        mo_file = os.path.join(locale_dir, "gnome-startup-manager.mo")

        with open(script, "w") as f:
            f.write("#!/usr/bin/env python3\n")
        with open(mo_file, "w") as f:
            f.write("v1\n")

        old_ts = 1700000000  # 2023-11-14
        os.utime(script, (old_ts, old_ts))
        os.utime(mo_file, (old_ts, old_ts))
        env = dict(os.environ, GIT_AUTHOR_DATE=f"@{old_ts}", GIT_COMMITTER_DATE=f"@{old_ts}")
        subprocess.run(["git", "add", "."], cwd=self.tmp, env=env, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=self.tmp, env=env, check=True)

        clean_ver = gsam.compute_version(repo_dir=self.tmp, script_path=script)
        expected_clean = datetime.datetime.fromtimestamp(old_ts).strftime("v%y%m%d.%H%M%S")
        self.assertEqual(clean_ver, expected_clean)

        # Modify ONLY a locale file (not baslangic-yoneticisi.py!) with a newer mtime
        new_ts = 1750000000
        with open(mo_file, "w") as f:
            f.write("v2\n")
        os.utime(mo_file, (new_ts, new_ts))

        dirty_ver = gsam.compute_version(repo_dir=self.tmp, script_path=script)
        expected_dirty = datetime.datetime.fromtimestamp(new_ts).strftime("v%y%m%d.%H%M%S")
        self.assertEqual(dirty_ver, expected_dirty)

        # Commit ONLY the locale file with an even newer commit timestamp
        commit2_ts = 1760000000
        env2 = dict(os.environ, GIT_AUTHOR_DATE=f"@{commit2_ts}", GIT_COMMITTER_DATE=f"@{commit2_ts}")
        subprocess.run(["git", "add", "."], cwd=self.tmp, env=env2, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "update translations"], cwd=self.tmp, env=env2, check=True)

        committed_ver = gsam.compute_version(repo_dir=self.tmp, script_path=script)
        expected_committed = datetime.datetime.fromtimestamp(commit2_ts).strftime("v%y%m%d.%H%M%S")
        self.assertEqual(committed_ver, expected_committed)

    def test_compute_version_non_git_directory_uses_mtime(self):
        script = os.path.join(self.tmp, "baslangic-yoneticisi.py")
        with open(script, "w") as f:
            f.write("#!/usr/bin/env python3\n")
        ts = 1740000000
        os.utime(script, (ts, ts))
        ver = gsam.compute_version(repo_dir=self.tmp, script_path=script)
        self.assertEqual(ver, datetime.datetime.fromtimestamp(ts).strftime("v%y%m%d.%H%M%S"))


class CLIFlagsTestCase(unittest.TestCase):
    def test_cli_version_exits_zero_without_display(self):
        env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}
        res = subprocess.run([sys.executable, APP_PATH, "--version"], capture_output=True, text=True, env=env, timeout=5)
        self.assertEqual(res.returncode, 0)
        self.assertRegex(res.stdout.strip(), r"^v\d{6}\.\d{6}$")

    def test_cli_help_exits_zero_without_display(self):
        env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}
        res = subprocess.run([sys.executable, APP_PATH, "--help"], capture_output=True, text=True, env=env, timeout=5)
        self.assertEqual(res.returncode, 0)
        self.assertIn("--tray", res.stdout)
        self.assertIn("--version", res.stdout)


class LocaleDetectionTestCase(unittest.TestCase):
    def test_detect_language_handles_variants(self):
        self.assertEqual(gsam.detect_language({"LANG": "tr_TR.UTF-8"}), "tr")
        self.assertEqual(gsam.detect_language({"LANG": "tr.UTF-8"}), "tr")
        self.assertEqual(gsam.detect_language({"LANGUAGE": "ru_RU:en_US", "LANG": "en_US.UTF-8"}), "ru")
        self.assertEqual(gsam.detect_language({"LC_ALL": "bg_BG.UTF-8", "LANG": "tr_TR.UTF-8"}), "bg")
        self.assertEqual(gsam.detect_language({"LANG": "C.UTF-8"}), "en")
        self.assertEqual(gsam.detect_language({}), "en")


class UnwrapAutostartTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gsam-unwrap-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.autostart = os.path.join(self.tmp, "autostart")
        self.scripts = os.path.join(self.tmp, "scripts")
        self.preserved_scripts = os.path.join(self.tmp, "preserved_scripts")
        os.makedirs(self.autostart)
        os.makedirs(self.scripts)

    def test_unwrap_restores_user_entry_and_preserves_inline_script_and_removes_gsam_tray(self):
        # 1. GSAM's own tray autostart entry -> should be deleted
        tray_path = os.path.join(self.autostart, "gsam-tray.desktop")
        with open(tray_path, "w") as f:
            f.write("[Desktop Entry]\nType=Application\nName=GSAM\nExec=baslangic-yoneticisi --tray\n")

        # 2. User app wrapped with runner.py -> should unwrap back to plain command
        user_app = os.path.join(self.autostart, "firefox.desktop")
        with open(user_app, "w") as f:
            f.write(
                "[Desktop Entry]\nType=Application\nName=Firefox\n"
                f"Exec=python3 {self.scripts}/runner.py {self.scripts}/pids/firefox.pid 'firefox --private-window' {self.scripts}/logs/firefox.log 0\n"
                "Terminal=false\nHidden=false\nX-GNOME-Autostart-enabled=true\n"
                "X-GSAM-Cmd=firefox --private-window\nX-GSAM-Terminal=false\nX-GSAM-TermSize=normal\n"
            )

        # 3. User inline custom script stored in CUSTOM_SCRIPTS_DIR -> script relocated so it keeps working!
        inline_sh = os.path.join(self.scripts, "my-backup.sh")
        with open(inline_sh, "w") as f:
            f.write("#!/usr/bin/env bash\necho backup\n")
        os.chmod(inline_sh, 0o755)
        inline_desktop = os.path.join(self.autostart, "my-backup.desktop")
        with open(inline_desktop, "w") as f:
            f.write(
                "[Desktop Entry]\nType=Application\nName=My Backup\n"
                f"Exec=gnome-terminal -- python3 {self.scripts}/runner.py {self.scripts}/pids/b.pid {inline_sh} {self.scripts}/logs/b.log 1\n"
                "Terminal=false\nHidden=false\nX-GNOME-Autostart-enabled=true\n"
                f"X-GSAM-Cmd={inline_sh}\nX-GSAM-Terminal=true\nX-GSAM-TermSize=normal\n"
            )

        count = gsam.unwrap_gsam_autostart_entries(
            autostart_dir=self.autostart,
            scripts_dir=self.scripts,
            preserved_scripts_dir=self.preserved_scripts,
        )
        self.assertEqual(count, 2)
        self.assertFalse(os.path.exists(tray_path))

        with open(user_app) as f:
            unwrapped_ff = f.read()
        self.assertIn("Exec=firefox --private-window\n", unwrapped_ff)
        self.assertNotIn("runner.py", unwrapped_ff)
        self.assertNotIn("X-GSAM-Cmd=", unwrapped_ff)

        # Simulate uninstall deleting scripts_dir
        shutil.rmtree(self.scripts)

        with open(inline_desktop) as f:
            unwrapped_inline = f.read()
        self.assertNotIn("runner.py", unwrapped_inline)
        self.assertIn("Terminal=true\n", unwrapped_inline)
        relocated_path = os.path.join(self.preserved_scripts, "my-backup.sh")
        self.assertTrue(os.path.isfile(relocated_path))
        self.assertIn(relocated_path, unwrapped_inline)


if __name__ == "__main__":
    unittest.main()
