"""
TDD tests for Task 3:
- Recursive descendant process-tree CPU/RAM calculation (`parse_ps_table`, `compute_tree_usage`)
- Exact executable/script process matching without substring false positives (`find_running_app_pid`)
- Real `RUNNER_PY_SOURCE` execution: graceful SIGTERM forwarding, bounded log headers, PID cleanup
- Real `MINIMIZE_WRAPPER_SH_SOURCE` execution: instant start on both Wayland and X11, safe argument passing (no `eval` injection)
"""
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
_spec = importlib.util.spec_from_file_location("gsam_t3", APP_PATH)
gsam = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gsam)


class ProcessTreeMetricsTestCase(unittest.TestCase):
    def test_compute_tree_usage_sums_all_descendant_generations(self):
        ps_sample = (
            "  100     1  0.1  10240 python3 /path/runner.py /p/app.pid 'sh -c myapp' /p/app.log 0\n"
            "  101   100  0.0   2048 /bin/sh -c myapp\n"
            "  102   101  4.5 102400 /usr/bin/myapp --daemon\n"
            "  103   102  2.4  51200 /usr/lib/myapp/worker --child\n"
            "  999     1  9.9 999999 /usr/bin/unrelated\n"
        )
        procs, children = gsam.parse_ps_table(ps_sample)
        usage = gsam.compute_tree_usage("100", procs, children)
        # Total RSS = 10240 + 2048 + 102400 + 51200 = 165888 KB = 162 MB; CPU = 0.1 + 0 + 4.5 + 2.4 = 7.0%
        self.assertIn("[100]", usage)
        self.assertIn("162MB", usage)
        self.assertIn("%7.0", usage)

    def test_find_running_app_pid_avoids_substring_false_positives_and_handles_env_prefix(self):
        ps_sample = (
            "  200     1  0.5  20480 /usr/bin/firefox --new-window --async-rendering\n"
            "  300     1  1.0  40960 /opt/discord/Discord --start-minimized\n"
            "  400     1  0.2  10240 python3 /home/u/my_daemon.py --port 8080\n"
        )
        procs, _ = gsam.parse_ps_table(ps_sample)

        # Command 'sync' MUST NOT match '--async-rendering' on PID 200!
        self.assertIsNone(gsam.find_running_app_pid("sync.desktop", "sync", procs, scripts_dir="/nonexistent"))

        # Command with `env VAR=1 /opt/discord/Discord %U` MUST match PID 300!
        self.assertEqual(
            gsam.find_running_app_pid(
                "discord.desktop",
                "env BAMF_DESKTOP_FILE_HINT=/var/lib/discord.desktop /opt/discord/Discord %U",
                procs,
                scripts_dir="/nonexistent",
            ),
            "300",
        )

        # Interpreter + script path MUST match PID 400, NOT arbitrary python3 processes!
        self.assertEqual(
            gsam.find_running_app_pid("daemon.desktop", "python3 /home/u/my_daemon.py", procs, scripts_dir="/nonexistent"),
            "400",
        )
        self.assertIsNone(
            gsam.find_running_app_pid("other.desktop", "python3 /home/u/other_script.py", procs, scripts_dir="/nonexistent")
        )


class RunnerAndWrapperExecutionTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gsam-run-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_runner_py_graceful_sigterm_logs_and_cleans_pid_file(self):
        runner_path = os.path.join(self.tmp, "runner.py")
        with open(runner_path, "w", encoding="utf-8") as f:
            f.write(gsam.RUNNER_PY_SOURCE)
        os.chmod(runner_path, 0o755)

        pid_file = os.path.join(self.tmp, "test.pid")
        log_file = os.path.join(self.tmp, "test.log")
        marker = os.path.join(self.tmp, "graceful.txt")

        # Child script traps SIGTERM and writes 'graceful' before exiting 0
        child_script = os.path.join(self.tmp, "child.py")
        with open(child_script, "w", encoding="utf-8") as f:
            f.write(
                "import signal, sys, time\n"
                f"marker = {marker!r}\n"
                "def on_term(s, f):\n"
                "    open(marker, 'w').write('graceful')\n"
                "    print('received sigterm', flush=True)\n"
                "    sys.exit(0)\n"
                "signal.signal(signal.SIGTERM, on_term)\n"
                "print('ready', flush=True)\n"
                "time.sleep(30)\n"
            )

        proc = subprocess.Popen(
            [sys.executable, runner_path, pid_file, f"{sys.executable} {child_script}", log_file, "0"]
        )
        self.addCleanup(lambda: proc.kill() if proc.poll() is None else None)

        # Wait until child writes 'ready' to log_file
        deadline = time.time() + 5.0
        while time.time() < deadline:
            if os.path.exists(pid_file) and os.path.exists(log_file):
                with open(log_file, "r", encoding="utf-8") as lf:
                    if "ready" in lf.read():
                        break
            time.sleep(0.05)

        self.assertTrue(os.path.exists(pid_file), "runner.py must write pid_file")

        stopped = gsam.stop_app_process("test", f"{sys.executable} {child_script}", pid_file_override=pid_file)
        self.assertTrue(stopped)
        rc = proc.wait(timeout=5)
        self.assertEqual(rc, 0)

        # Verify child got polite SIGTERM (not immediate SIGKILL) and pid_file was cleaned up
        self.assertTrue(os.path.exists(marker), "runner.py should give child SIGTERM before SIGKILL")
        self.assertFalse(os.path.exists(pid_file), "runner.py should remove its own pid_file on exit")
        with open(log_file, "r", encoding="utf-8") as lf:
            log_data = lf.read()
        self.assertIn("ready", log_data)
        self.assertIn("received sigterm", log_data)

    def test_runner_py_escalates_to_sigkill_when_child_ignores_sigterm(self):
        runner_path = os.path.join(self.tmp, "runner.py")
        with open(runner_path, "w", encoding="utf-8") as f:
            f.write(gsam.RUNNER_PY_SOURCE)
        os.chmod(runner_path, 0o755)

        pid_file = os.path.join(self.tmp, "stubborn.pid")
        log_file = os.path.join(self.tmp, "stubborn.log")
        stubborn = os.path.join(self.tmp, "stubborn.py")
        with open(stubborn, "w", encoding="utf-8") as f:
            f.write(
                "import signal, time\n"
                "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
                "print('stubborn-ready', flush=True)\n"
                "time.sleep(30)\n"
            )

        proc = subprocess.Popen(
            [sys.executable, runner_path, pid_file, f"exec {sys.executable} {stubborn}", log_file, "0"]
        )
        self.addCleanup(lambda: proc.kill() if proc.poll() is None else None)

        deadline = time.time() + 5.0
        while time.time() < deadline:
            if os.path.exists(log_file):
                with open(log_file, "r", encoding="utf-8") as lf:
                    if "stubborn-ready" in lf.read():
                        break
            time.sleep(0.05)

        self.assertTrue(gsam.stop_app_process("stubborn", stubborn, pid_file_override=pid_file))
        rc = proc.wait(timeout=5)
        self.assertEqual(rc, 0)
        self.assertFalse(os.path.exists(pid_file))

    def test_minimize_wrapper_fast_on_wayland_and_x11_without_eval_injection(self):
        wrapper_path = os.path.join(self.tmp, "minimize_wrapper.sh")
        with open(wrapper_path, "w", encoding="utf-8") as f:
            f.write(gsam.MINIMIZE_WRAPPER_SH_SOURCE)
        os.chmod(wrapper_path, 0o755)

        out_file = os.path.join(self.tmp, "out.txt")
        helper = os.path.join(self.tmp, "echo_args.py")
        with open(helper, "w", encoding="utf-8") as f:
            f.write(
                "import sys\n"
                f"open({out_file!r}, 'w').write('|'.join(sys.argv[1:]))\n"
            )

        for session_type in ("wayland", "x11"):
            if os.path.exists(out_file):
                os.remove(out_file)
            env = dict(os.environ, XDG_SESSION_TYPE=session_type)
            if session_type == "wayland":
                env["WAYLAND_DISPLAY"] = "wayland-0"
            t0 = time.monotonic()
            # Pass an argument containing spaces and $(...) to prove no double-eval shell injection!
            literal_arg = "hello world $(echo INJECTED)"
            res = subprocess.run(
                [wrapper_path, "MINIMIZE_TEST", sys.executable, helper, literal_arg],
                env=env, capture_output=True, text=True, timeout=5,
            )
            elapsed = time.monotonic() - t0
            self.assertEqual(res.returncode, 0)
            self.assertLess(elapsed, 1.0, f"minimize_wrapper stalled ({elapsed:.2f}s) on {session_type}")
            with open(out_file, "r", encoding="utf-8") as f:
                self.assertEqual(f.read(), literal_arg)


if __name__ == "__main__":
    unittest.main()
