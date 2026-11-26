"""
TDD tests for Task 4:
- `systemd` unit `%` -> `%%` specifier escaping & round-trip (`date +%Y-%m-%d`)
- `interval` timer writing both `OnActiveSec=` and `OnUnitActiveSec=`
- `validate_calendar_spec` via `systemd-analyze calendar`
- `parse_calendar_spec_for_ui` (everyday, weekdays, date, advanced)
- Non-destructive rollback when editing an existing scheduled task fails
- Batch `systemctl --user show` parser (`parse_systemctl_show_timers`)
"""
import importlib.util
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))
from stub_gi import install_stub_gi

install_stub_gi()

APP_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "baslangic-yoneticisi.py"))
_spec = importlib.util.spec_from_file_location("gsam_t4", APP_PATH)
gsam = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gsam)


class SystemdSchedulerEngineTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gsam-sched-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        gsam.SYSTEMD_USER_DIR = os.path.join(self.tmp, "systemd_user")
        gsam.CUSTOM_SCRIPTS_DIR = os.path.join(self.tmp, "scripts")
        os.makedirs(gsam.SYSTEMD_USER_DIR)
        os.makedirs(gsam.CUSTOM_SCRIPTS_DIR)
        self.mgr = object.__new__(gsam.AutostartManager)

    def test_interval_timer_writes_both_on_active_sec_and_on_unit_active_sec(self):
        self.mgr._write_systemd_files("gsam-int1", "Sync Job", "/usr/bin/true", "interval", "15", "min")
        timer_path = os.path.join(gsam.SYSTEMD_USER_DIR, "gsam-int1.timer")
        with open(timer_path, "r", encoding="utf-8") as f:
            timer_txt = f.read()
        self.assertIn("OnActiveSec=15min", timer_txt)
        self.assertIn("OnUnitActiveSec=15min", timer_txt)

    def test_percent_specifier_roundtrip_in_command_and_name(self):
        cmd = "tar -czf /tmp/backup-$(date +%Y-%m-%d_%H%M).tar.gz ~/Belgeler"
        name = "Yedek %100"
        self.mgr._write_systemd_files("gsam-pct1", name, cmd, "calendar", "*-*-* 09:00:00", "", is_terminal=True)

        srv_path = os.path.join(gsam.SYSTEMD_USER_DIR, "gsam-pct1.service")
        tmr_path = os.path.join(gsam.SYSTEMD_USER_DIR, "gsam-pct1.timer")
        with open(srv_path, "r", encoding="utf-8") as f:
            srv_txt = f.read()
        self.assertIn("%%Y-%%m-%%d_%%H%%M", srv_txt)
        self.assertIn("Yedek %%100", srv_txt)

        parsed = self.mgr._parse_systemd_task_files("gsam-pct1", tmr_path, srv_path)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["name"], name)
        self.assertEqual(parsed["cmd"], cmd)
        self.assertTrue(parsed["is_terminal"])
        self.assertEqual(parsed["type"], "calendar")
        self.assertEqual(parsed["val1"], "*-*-* 09:00:00")

    def test_validate_calendar_spec(self):
        ok, _ = gsam.validate_calendar_spec("Mon,Fri *-*-* 09:30:00")
        self.assertTrue(ok)
        bad_empty, msg_empty = gsam.validate_calendar_spec("   ")
        self.assertFalse(bad_empty)
        self.assertTrue(bool(msg_empty))
        if shutil.which("systemd-analyze"):
            bad_expr, msg_expr = gsam.validate_calendar_spec("not-a-calendar-expression-xyz")
            self.assertFalse(bad_expr)
            self.assertTrue(bool(msg_expr))

    def test_parse_calendar_spec_for_ui_modes(self):
        c1 = gsam.parse_calendar_spec_for_ui("*-*-* 08:05:00")
        self.assertEqual(c1["mode"], "everyday")
        self.assertEqual((c1["hour"], c1["minute"]), (8, 5))

        c2 = gsam.parse_calendar_spec_for_ui("Mon,Wed,Fri *-*-* 19:45:00")
        self.assertEqual(c2["mode"], "weekdays")
        self.assertEqual(c2["days"], ["Mon", "Wed", "Fri"])
        self.assertEqual((c2["hour"], c2["minute"]), (19, 45))

        c3 = gsam.parse_calendar_spec_for_ui("2026-12-31 23:59:00")
        self.assertEqual(c3["mode"], "date")
        self.assertEqual(c3["date"], (2026, 12, 31))
        self.assertEqual((c3["hour"], c3["minute"]), (23, 59))

        c4 = gsam.parse_calendar_spec_for_ui("*-*-01/2 00/4:00:00")
        self.assertEqual(c4["mode"], "advanced")
        self.assertEqual(c4["raw"], "*-*-01/2 00/4:00:00")

    def test_failed_edit_rolls_back_existing_unit_files_instead_of_deleting_them(self):
        # Seed a working existing task
        self.mgr._write_systemd_files("gsam-keep", "Original Task", "/bin/echo ok", "interval", "10", "min")
        srv_path = os.path.join(gsam.SYSTEMD_USER_DIR, "gsam-keep.service")
        tmr_path = os.path.join(gsam.SYSTEMD_USER_DIR, "gsam-keep.timer")
        with open(srv_path) as f:
            orig_srv = f.read()
        with open(tmr_path) as f:
            orig_tmr = f.read()

        # Simulate failing activator (e.g., systemctl enable returns non-zero)
        ok, err = self.mgr.apply_scheduled_task_transaction(
            task_id="gsam-keep",
            name="Broken Edit",
            cmd="/bin/echo broken",
            t_type="calendar",
            v1="invalid-calendar-spec-!!!",
            v2="",
            is_terminal=False,
            activator=lambda _tid: (False, "Failed to parse calendar specification"),
        )
        self.assertFalse(ok)
        self.assertIn("calendar", err.lower())
        self.assertTrue(os.path.exists(srv_path), "Existing .service must NOT be deleted on failed edit!")
        self.assertTrue(os.path.exists(tmr_path), "Existing .timer must NOT be deleted on failed edit!")
        with open(srv_path) as f:
            self.assertEqual(f.read(), orig_srv)
        with open(tmr_path) as f:
            self.assertEqual(f.read(), orig_tmr)

    def test_parse_systemctl_show_timers(self):
        sample = (
            "Id=gsam-a1.timer\n"
            "ActiveState=active\n"
            "UnitFileState=enabled\n"
            "NextElapseUSecRealtime=Fri 2026-11-27 09:00:00 +03\n"
            "\n"
            "Id=gsam-b2.timer\n"
            "ActiveState=inactive\n"
            "UnitFileState=disabled\n"
            "NextElapseUSecRealtime=n/a\n"
        )
        parsed = gsam.parse_systemctl_show_timers(sample)
        self.assertTrue(parsed["gsam-a1.timer"]["enabled"])
        self.assertIn("2026-11-27 09:00:00", parsed["gsam-a1.timer"]["next_run"])
        self.assertFalse(parsed["gsam-b2.timer"]["enabled"])
        self.assertEqual(parsed["gsam-b2.timer"]["next_run"], "-")


if __name__ == "__main__":
    unittest.main()
