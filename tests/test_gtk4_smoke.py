"""
TDD tests for Task 5:
- Log reading and clearing (`read_log_entries`, `clear_log_file`)
- Tray login autostart management (`set_tray_autostart_enabled`, `is_tray_autostart_enabled`)
- Search filter across Name + Command + Comment (`matches_app_search`)
- Real GTK 4 + Libadwaita (`Adw 1`) instantiation & page structure smoke test (including `page_logs` and HeaderBar `btn_open` visibility)
"""
import importlib.util
import json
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
_spec = importlib.util.spec_from_file_location("gsam_t5", APP_PATH)
gsam = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gsam)


class LogsAndSettingsHelpersTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gsam-ui-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.scripts = os.path.join(self.tmp, "scripts")
        self.autostart = os.path.join(self.tmp, "autostart")
        os.makedirs(os.path.join(self.scripts, "logs"), exist_ok=True)
        os.makedirs(self.autostart, exist_ok=True)

    def test_read_and_clear_log_file(self):
        log_path = os.path.join(self.scripts, "logs", "demo.desktop.log")
        with open(log_path, "w", encoding="utf-8") as f:
            f.write("=== START ===\nhello log world\n")

        content = gsam.read_log_entries("demo.desktop", is_sched=False, scripts_dir=self.scripts)
        self.assertIn("hello log world", content)

        gsam.clear_log_file("demo.desktop", scripts_dir=self.scripts)
        after = gsam.read_log_entries("demo.desktop", is_sched=False, scripts_dir=self.scripts)
        self.assertNotIn("hello log world", after)

    def test_tray_autostart_toggle(self):
        self.assertFalse(gsam.is_tray_autostart_enabled(self.autostart))
        gsam.set_tray_autostart_enabled(True, self.autostart)
        self.assertTrue(gsam.is_tray_autostart_enabled(self.autostart))
        tray_file = os.path.join(self.autostart, "gsam-tray.desktop")
        self.assertTrue(os.path.isfile(tray_file))
        with open(tray_file, "r", encoding="utf-8") as f:
            txt = f.read()
        self.assertIn("--tray", txt)

        gsam.set_tray_autostart_enabled(False, self.autostart)
        self.assertFalse(gsam.is_tray_autostart_enabled(self.autostart))
        self.assertFalse(os.path.exists(tray_file))

    def test_matches_app_search_checks_name_command_and_comment(self):
        self.assertTrue(gsam.matches_app_search("firefox", "Web Browser", "/usr/bin/firefox", "Browse web"))
        self.assertTrue(gsam.matches_app_search("yedek", "Backup", "/bin/rsync", "Günlük yedekleme görevi"))
        self.assertFalse(gsam.matches_app_search("spotify", "Web Browser", "/usr/bin/firefox", "Browse web"))


class RealGtk4SmokeTestCase(unittest.TestCase):
    def test_gtk4_adwaita_window_and_pages_instantiate(self):
        if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            self.skipTest("No GUI display attached")

        tmp_home = tempfile.mkdtemp(prefix="gsam-gtk4-home-")
        self.addCleanup(shutil.rmtree, tmp_home, ignore_errors=True)

        probe_code = (
            "import importlib.util, json, os\n"
            f"spec = importlib.util.spec_from_file_location('gsam_real', {APP_PATH!r})\n"
            "m = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(m)\n"
            "from gi.repository import Gtk, Adw\n"
            "Adw.init()\n"
            "assert Gtk.get_major_version() == 4, f'Expected GTK 4, got {Gtk.get_major_version()}'\n"
            "win = m.AutostartManager()\n"
            "pages = []\n"
            "for name in ('page_apps', 'page_sched', 'page_logs', 'page_settings', 'page_shortcuts', 'page_about'):\n"
            "    if win.stack.get_child_by_name(name) is not None:\n"
            "        pages.append(name)\n"
            "win.stack.set_visible_child_name('page_settings')\n"
            "win.on_stack_page_changed(win.stack, None)\n"
            "btn_open_hidden_on_settings = not win.btn_open.get_visible()\n"
            "win.close()\n"
            "print(json.dumps({'gtk': Gtk.get_major_version(), 'pages': pages, 'btn_open_hidden': btn_open_hidden_on_settings}))\n"
        )
        env = dict(os.environ, HOME=tmp_home)
        res = subprocess.run([sys.executable, "-c", probe_code], env=env, capture_output=True, text=True, timeout=10)
        self.assertEqual(res.returncode, 0, f"GTK4 probe failed:\nSTDOUT:{res.stdout}\nSTDERR:{res.stderr}")
        payload = json.loads(res.stdout.strip().splitlines()[-1])
        self.assertEqual(payload["gtk"], 4)
        self.assertEqual(
            payload["pages"],
            ["page_apps", "page_sched", "page_logs", "page_settings", "page_shortcuts", "page_about"],
        )
        self.assertTrue(payload["btn_open_hidden"])

    def test_gtk4_dialogs_and_tray_helper_ipc(self):
        if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            self.skipTest("No GUI display attached")

        tmp_home = tempfile.mkdtemp(prefix="gsam-dlg-home-")
        self.addCleanup(shutil.rmtree, tmp_home, ignore_errors=True)

        probe_code = (
            "import importlib.util, json\n"
            f"spec = importlib.util.spec_from_file_location('gsam_dlg', {APP_PATH!r})\n"
            "m = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(m)\n"
            "from gi.repository import Adw\n"
            "Adw.init()\n"
            "win = m.AutostartManager()\n"
            "app_dlg = m.AppDialog(win, 'Test Add')\n"
            "sched_dlg = m.ScheduleDialog(win, 'Test Sched', task={'id': 'gsam-1', 'name': 'T', 'cmd': 'echo 1', 'is_terminal': True, 'type': 'calendar', 'val_cal': 'Mon,Fri *-*-* 09:30:00'})\n"
            "cal_out = sched_dlg.get_cal_string()\n"
            "sched_adv = m.ScheduleDialog(win, 'Test Adv', task={'id': 'gsam-2', 'name': 'T2', 'cmd': 'echo 2', 'is_terminal': False, 'type': 'calendar', 'val_cal': '*-*-01/2 00/4:00:00'})\n"
            "adv_out = sched_adv.get_cal_string()\n"
            "app_dlg.close(); sched_dlg.close(); sched_adv.close(); win.close()\n"
            "print(json.dumps({'cal_out': cal_out, 'adv_out': adv_out, 'adv_checked': sched_adv.chk_adv.get_active()}))\n"
        )
        env = dict(os.environ, HOME=tmp_home)
        res = subprocess.run([sys.executable, "-c", probe_code], env=env, capture_output=True, text=True, timeout=10)
        self.assertEqual(res.returncode, 0, f"Dialog probe failed:\n{res.stderr}")
        out = json.loads(res.stdout.strip().splitlines()[-1])
        self.assertEqual(out["cal_out"], "Mon,Fri *-*-* 09:30:00")
        self.assertTrue(out["adv_checked"])
        self.assertEqual(out["adv_out"], "*-*-01/2 00/4:00:00")

        # Also test isolated --tray-helper subprocess lifecycle
        proc = subprocess.Popen(
            [sys.executable, APP_PATH, "--tray-helper"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        first_line = proc.stdout.readline().strip()
        self.assertEqual(json.loads(first_line).get("event"), "ready")
        proc.stdin.write(json.dumps({"op": "menu", "labels": {"quick_launch": "QL"}, "items": [{"id": "a.desktop", "name": "App A"}]}) + "\n")
        proc.stdin.write(json.dumps({"op": "quit"}) + "\n")
        proc.stdin.flush()
        try:
            self.assertEqual(proc.wait(timeout=5), 0)
        finally:
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream:
                    stream.close()


if __name__ == "__main__":
    unittest.main()
