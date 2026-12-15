"""Offline transport leases: real flock/subprocesses, mocked device I/O."""
from __future__ import annotations

import contextlib
import io
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

from analysis import device_session as sessions, mac_cli
from labelprinter import core


class TransportSessionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="deli-session-test-")
        self.addCleanup(directory.cleanup)
        self.directory = directory.name
        self.enterContext(patch.object(sessions.tempfile, "gettempdir", return_value=self.directory))
        self.enterContext(patch.dict(os.environ))
        os.environ.pop(sessions.SESSION_FD_ENV, None)
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.enterContext(contextlib.redirect_stderr(io.StringIO()))
        self.run_process = subprocess.run

    def child(self, code, **kwargs):
        preamble = "import tempfile\ntempfile.tempdir = " + repr(self.directory) + "\n"
        return self.run_process(
            [sys.executable, "-B", "-c", preamble + textwrap.dedent(code)],
            capture_output=True, text=True, timeout=5, **kwargs,
        )

    def assert_busy(self):
        with self.assertRaisesRegex(RuntimeError, "忙"):
            with sessions.device_session():
                self.fail("independent entry acquired the device lease")

    def test_direct_cli_print_and_query_reject_busy_session_before_transport(self):
        with sessions.device_session(), patch.object(mac_cli, "image_job", return_value=b"job"), \
                patch.object(mac_cli, "SPP") as helper, \
                patch.object(mac_cli.subprocess, "run") as run, \
                patch.object(mac_cli, "_find_serial_port") as find:
            helper.is_file.return_value = True
            self.assertEqual(mac_cli.print_image(None, "mock", 1, 1, Path("unused"), True), 6)
            self.assertEqual(mac_cli.query_rfid(None, "mock", 1, 1), 6)
            run.assert_not_called()
            find.assert_not_called()

    def test_dry_run_never_requests_session_even_when_inheritance_is_invalid(self):
        os.environ[sessions.SESSION_FD_ENV] = "invalid"
        with patch.object(mac_cli, "image_job", return_value=b"job"), \
                patch.object(mac_cli, "device_session", side_effect=AssertionError("dry run took lock")), \
                patch.object(mac_cli.subprocess, "run") as run:
            self.assertEqual(mac_cli.print_image(None, "mock", 1, 1, Path("unused"), False), 0)
        run.assert_not_called()

    def test_direct_cli_holds_lock_during_helper_and_serial_fallback(self):
        def helper_run(*args, **kwargs):
            self.assert_busy()
            self.assertEqual(kwargs["env"][sessions.SESSION_FD_ENV], str(kwargs["pass_fds"][0]))
            return subprocess.CompletedProcess([], 4, "", "open failed")

        def serial(*args, **kwargs):
            self.assert_busy()
            return 8

        with patch.object(mac_cli, "image_job", return_value=b"job"), \
                patch.object(mac_cli, "SPP") as helper, \
                patch.object(mac_cli.subprocess, "run", side_effect=helper_run), \
                patch.object(mac_cli, "_find_serial_port", return_value="mock-port"), \
                patch.object(mac_cli, "_send_via_serial_port", side_effect=serial) as send, \
                patch.object(mac_cli, "_query_rfid_serial", side_effect=lambda *a: (self.assert_busy() or [b"\xfa\x00"])) as query:
            helper.is_file.return_value = True
            self.assertEqual(mac_cli.print_image(None, "mock", 1, 1, Path("unused"), True), 8)
            self.assertEqual(mac_cli.query_rfid(None, "mock", 1, 1), 0)
            send.assert_called_once()
            query.assert_called_once()
        with sessions.device_session():
            pass

    def test_cli_ack_loss_and_timeout_never_fall_back_or_resend(self):
        for result in (subprocess.CompletedProcess([], 8, "EXPECTED_ACK_RECEIVED\n", "lost ACK"),
                       subprocess.TimeoutExpired("mock", 1, output=b"IMAGE_PAYLOAD_SENT\n")):
            with self.subTest(result=result), \
                    patch.object(mac_cli, "image_job", return_value=b"job"), \
                    patch.object(mac_cli, "SPP") as helper, \
                    patch.object(mac_cli.subprocess, "run", side_effect=[result]) as run, \
                    patch.object(mac_cli, "_find_serial_port") as find:
                helper.is_file.return_value = True
                self.assertIn(mac_cli.print_image(None, "mock", 1, 1, Path("unused"), True), (6, 8))
                run.assert_called_once()
                find.assert_not_called()
            with sessions.device_session():
                pass

    def test_inherited_fd_works_in_real_child_and_child_does_not_unlock_parent(self):
        with sessions.device_session() as fd:
            result = self.child('''
                from analysis.device_session import device_session
                with device_session(inherit=True):
                    print("inherited")
                print("closed child lease")
            ''', **sessions.session_subprocess_args(fd))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.splitlines(), ["inherited", "closed child lease"])
            self.assert_busy()
        with sessions.device_session():
            pass

    def test_independent_child_is_excluded_without_inherited_fd(self):
        with sessions.device_session():
            result = self.child('''
                from analysis.device_session import device_session
                try:
                    with device_session(inherit=True):
                        raise AssertionError("child bypassed parent lock")
                except RuntimeError:
                    print("busy")
            ''')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "busy")

    def test_live_child_retains_lock_after_parent_context_closes(self):
        code = "import tempfile\ntempfile.tempdir = " + repr(self.directory) + "\n" + textwrap.dedent('''
            import sys
            from analysis.device_session import device_session
            with device_session(inherit=True):
                print("ready", flush=True)
                sys.stdin.readline()
        ''')
        child = None
        try:
            with sessions.device_session() as fd:
                child = subprocess.Popen(
                    [sys.executable, "-B", "-c", code], stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                    **sessions.session_subprocess_args(fd),
                )
            # No reliance on scheduling: the inherited descriptor exists even
            # before the child has imported the session module.
            self.assert_busy()
            stdout, stderr = child.communicate("release\n", timeout=5)
            self.assertEqual(child.returncode, 0, stderr)
            self.assertEqual(stdout.strip(), "ready")
        finally:
            if child is not None and child.poll() is None:
                child.kill()
                child.communicate(timeout=5)
        with sessions.device_session():
            pass

    def test_script_mode_import_uses_the_same_lock(self):
        with sessions.device_session():
            result = self.child('''
                import runpy
                import sys
                sys.path.insert(0, "analysis")
                cli = runpy.run_path("analysis/mac_cli.py", run_name="offline_cli")
                code = cli["query_rfid"](None, "mock", 1, 1)
                assert code == 6, code
            ''')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("忙", result.stderr)

    def test_invalid_or_wrong_inode_fd_is_rejected_and_parent_lock_is_preserved(self):
        with sessions.device_session(), tempfile.TemporaryFile() as unrelated:
            for value in ("invalid", "-1", "999999", str(unrelated.fileno())):
                with self.subTest(value=value):
                    os.environ[sessions.SESSION_FD_ENV] = value
                    with self.assertRaises(RuntimeError):
                        with sessions.device_session(inherit=True):
                            self.fail("invalid inherited session accepted")
                    self.assert_busy()

    def test_same_inode_independent_open_cannot_impersonate_parent_lease(self):
        path = Path(self.directory) / f"deli-label-printer-{os.getuid()}.lock"
        with sessions.device_session(), path.open("a") as unrelated:
            os.environ[sessions.SESSION_FD_ENV] = str(unrelated.fileno())
            with self.assertRaisesRegex(RuntimeError, "忙"):
                with sessions.device_session(inherit=True):
                    self.fail("same-inode independent open bypassed lock")
            self.assert_busy()

    def test_core_cli_round_trip_inherits_lease_without_deadlock(self):
        # Launch a Python child instead of Bluetooth. It calls the actual CLI
        # API while mocking only the native transport helper in that process.
        def run_cli(command, **kwargs):
            self.assert_busy()
            result = self.child('''
                import subprocess
                from pathlib import Path
                from unittest.mock import patch
                from analysis import mac_cli
                with patch.object(mac_cli, "image_job", return_value=b"job"), \\
                        patch.object(mac_cli, "SPP") as helper, \\
                        patch.object(mac_cli.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "FINAL_ACK_RECEIVED\\n", "")):
                    helper.is_file.return_value = True
                    raise SystemExit(mac_cli.print_image(None, "mock", 1, 1, Path("unused"), True))
            ''', pass_fds=kwargs["pass_fds"], env=kwargs["env"])
            self.assert_busy()
            self.assertEqual(result.returncode, 0, result.stderr)
            return result

        with patch.object(core.subprocess, "run", side_effect=run_cli) as run:
            result = core.print_image("unused", name="mock", send=True)
        run.assert_called_once()
        self.assertEqual(result["state"], "acknowledged")
        with sessions.device_session():
            pass

    def test_core_entries_pass_lease_to_transport_and_release_after_return(self):
        from PIL import Image
        png = io.BytesIO()
        Image.new("L", (96, 224), 255).save(png, format="PNG")

        def run_helper(*args, **kwargs):
            self.assert_busy()
            fd, = kwargs["pass_fds"]
            self.assertEqual(kwargs["env"][sessions.SESSION_FD_ENV], str(fd))
            self.assertTrue(os.fstat(fd))
            return subprocess.CompletedProcess([], 0, "RX 2: FA 00\nFINAL_ACK_RECEIVED\n", "")

        for operation in (lambda: core.feed_paper("mock", send=True),
                          lambda: core.printer_status("mock"),
                          lambda: core.print_image("unused", name="mock", send=True),
                          lambda: core.print_png(png.getvalue(), "mock", confirmed=True)):
            with self.subTest(operation=operation), patch.object(core.subprocess, "run", side_effect=run_helper) as run:
                operation()
                run.assert_called_once()
            with sessions.device_session():
                pass


if __name__ == "__main__":
    unittest.main()
