"""
TDD tests for Linux Mint Cinnamon (Mint 21.x & Mint 22.x) compatibility:
1. Pure GTK 4 fallback (`GSAM_FORCE_NO_ADW=1`) when `gir1.2-adw-1` is not installed
2. Universal modal dialog (`present_confirm_dialog` / `show_error_dialog`) working without `Adw.MessageDialog` (Mint 21 ships Adw 1.1, which lacks `Adw.MessageDialog`)
3. Cinnamon `.desktop` keys (`X-Cinnamon-Autostart-Delay`, `X-Cinnamon-Autostart-enabled=false`)
4. `XApp` (`gir1.2-xapp-1.0`) system tray availability detection on Mint Cinnamon
5. Cinnamon dark theme (`Mint-Y-Dark*`) detection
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
_spec = importlib.util.spec_from_file_location("gsam_mint", APP_PATH)
gsam = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gsam)


class MintCinnamonCompatTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gsam-mint-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        gsam.AUTOSTART_DIR = os.path.join(self.tmp, "autostart")
        gsam.SYS_AUTOSTART_DIR = os.path.join(self.tmp, "sys_autostart")
        gsam.CUSTOM_SCRIPTS_DIR = os.path.join(self.tmp, "scripts")
        for d in (gsam.AUTOSTART_DIR, gsam.SYS_AUTOSTART_DIR, gsam.CUSTOM_SCRIPTS_DIR):
            os.makedirs(d, exist_ok=True)
        self.mgr = object.__new__(gsam.AutostartManager)

    def test_cinnamon_autostart_keys_parsed(self):
        cinn_file = os.path.join(gsam.AUTOSTART_DIR, "mintwelcome.desktop")
        with open(cinn_file, "w", encoding="utf-8") as f:
            f.write(
                "[Desktop Entry]\n"
                "Type=Application\n"
                "Name=Welcome Screen\n"
                "Exec=mintwelcome-launcher\n"
                "X-Cinnamon-Autostart-Delay=12\n"
                "X-Cinnamon-Autostart-enabled=false\n"
            )
        app = self.mgr.parse_desktop_file(cinn_file)
        self.assertEqual(app.delay, 12)
        self.assertFalse(app.enabled)

    def test_cinnamon_dark_theme_detection_helper(self):
        self.assertTrue(gsam.is_cinnamon_dark_theme("X-Cinnamon", "Mint-Y-Dark-Aqua"))
        self.assertTrue(gsam.is_cinnamon_dark_theme("X-Cinnamon", "Mint-L-Dark"))
        self.assertFalse(gsam.is_cinnamon_dark_theme("X-Cinnamon", "Mint-Y-Aqua"))
        self.assertFalse(gsam.is_cinnamon_dark_theme("GNOME", "Mint-Y-Dark"))

    def test_tray_detection_recognizes_xapp_typelib(self):
        class FakeRepo:
            def enumerate_versions(self, ns):
                return ["1.0"] if ns == "XApp" else []

        self.assertTrue(gsam._has_tray_typelib(FakeRepo()))

    def test_pure_gtk4_fallback_without_libadwaita_and_mint21_dialogs(self):
        if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            self.skipTest("No GUI display attached")

        tmp_home = tempfile.mkdtemp(prefix="gsam-noadw-home-")
        self.addCleanup(shutil.rmtree, tmp_home, ignore_errors=True)

        probe = (
            "import importlib.util, json, os\n"
            "os.environ['GSAM_FORCE_NO_ADW'] = '1'\n"
            f"spec = importlib.util.spec_from_file_location('gsam_noadw', {APP_PATH!r})\n"
            "m = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(m)\n"
            "assert not m.ADW_AVAILABLE, 'Expected ADW_AVAILABLE=False under GSAM_FORCE_NO_ADW=1'\n"
            "win = m.AutostartManager()\n"
            "dlg = m.present_confirm_dialog(win, 'Test', 'Body', [('cancel', 'No', False), ('ok', 'Yes', True)], on_response=lambda r: None)\n"
            "app_dlg = m.AppDialog(win, 'Add')\n"
            "sched_dlg = m.ScheduleDialog(win, 'Sched')\n"
            "pages = [n for n in ('page_apps', 'page_sched', 'page_logs', 'page_settings', 'page_shortcuts', 'page_about') if win.stack.get_child_by_name(n) is not None]\n"
            "dlg.close(); app_dlg.close(); sched_dlg.close(); win.close()\n"
            "print(json.dumps({'adw': m.ADW_AVAILABLE, 'pages': pages}))\n"
        )
        env = dict(os.environ, HOME=tmp_home, GSAM_FORCE_NO_ADW="1")
        res = subprocess.run([sys.executable, "-c", probe], env=env, capture_output=True, text=True, timeout=10)
        self.assertEqual(res.returncode, 0, f"No-Adw GTK4 fallback failed:\nSTDOUT:{res.stdout}\nSTDERR:{res.stderr}")
        out = json.loads(res.stdout.strip().splitlines()[-1])
        self.assertFalse(out["adw"])
        self.assertEqual(len(out["pages"]), 6)


if __name__ == "__main__":
    unittest.main()
