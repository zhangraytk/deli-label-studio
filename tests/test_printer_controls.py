"""Offline control regressions: no helper process or Bluetooth device is used."""
from __future__ import annotations

import contextlib
import io
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import call, patch

from analysis import mac_cli, mac_rfid
from analysis.printer_controls import feed_job
from analysis.q1a_ss_capture import INIT, build_image_job, density_command
from labelprinter import core, swift_bridge
from labelprinter.canvas_model import CanvasModel
from labelprinter.print_queue import PrintQueue
from labelprinter.printer_controller import PrinterController


TARGET = "Q1A-offline-test"
DEFAULT_INIT = bytes.fromhex("10 FF 10 00 01")
INVALID_DOTS = (0, -1, 81, 256, True, False, 8.0, "8", None)
INVALID_DENSITIES = (True, False, 1.0, "1", None, [], {})


def completed(code=0, stdout="", stderr=""):
    return subprocess.CompletedProcess(["mock-helper"], code, stdout, stderr)


def rfid_frame(fields=b"w=15&h=30&t=gaps&p=QH11A&s=70&c=white"):
    payload = b"OFFLINE-TAG|1|" + fields
    return bytes((0xFA, 1, len(payload) + 3)) + payload


class OfflineControlsTestCase(unittest.TestCase):
    def setUp(self):
        # Real flock is exercised, but never on the user's device-session file.
        directory = tempfile.TemporaryDirectory(prefix="deli-controls-test-")
        self.addCleanup(directory.cleanup)
        self.enterContext(patch("labelprinter.core.tempfile.gettempdir", return_value=directory.name))
        self.run = self.enterContext(patch(
            "subprocess.run", side_effect=AssertionError("unexpected subprocess")
        ))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("unexpected process")))
        self.enterContext(patch(
            "labelprinter.print_queue.Thread", side_effect=AssertionError("unexpected print worker")
        ))

    def helper_result(self, result):
        self.run.side_effect = None
        self.run.return_value = result

    @contextlib.contextmanager
    def controller_worker(self):
        """Release and join even if an assertion fails while the worker is blocked."""
        release = threading.Event()
        threads = []

        def thread_factory(*args, **kwargs):
            thread = threading.Thread(*args, **kwargs)
            threads.append(thread)
            return thread

        with patch("labelprinter.printer_controller.Thread", side_effect=thread_factory):
            try:
                yield release
            finally:
                release.set()
                for thread in threads:
                    thread.join(3)
                    self.assertFalse(thread.is_alive(), "device worker leaked")


class FeedControlTests(OfflineControlsTestCase):
    def test_feed_envelope_and_valid_boundaries(self):
        for dots in (1, 8, 80):
            with self.subTest(dots=dots):
                self.assertEqual(feed_job(dots), bytes.fromhex("10 FF F1 02 1B 4A")
                                 + bytes((dots,)) + bytes.fromhex("10 FF F1 45"))

    def test_invalid_feed_is_rejected_before_lock_or_transport(self):
        with patch.object(core, "device_session") as session:
            for dots in INVALID_DOTS:
                with self.subTest(dots=dots):
                    with self.assertRaises(ValueError):
                        feed_job(dots)
                    with self.assertRaises(ValueError):
                        core.feed_paper(TARGET, dots, send=True)
            session.assert_not_called()
        self.run.assert_not_called()

    def test_feed_defaults_to_dry_run_and_requires_literal_true_to_send(self):
        with patch.object(core, "device_session") as session:
            default = core.feed_paper(TARGET)
            self.assertEqual((default["state"], default["dots"], default["transmitted"]),
                             ("dry_run", 8, False))
            self.assertTrue(default["experimental"])
            for send in (False, None, 1, "true"):
                with self.subTest(send=send):
                    self.assertFalse(core.feed_paper(TARGET, send=send)["transmitted"])
            session.assert_not_called()
        self.run.assert_not_called()

    def test_unconfirmed_feed_is_sent_once_and_never_claims_physical_success(self):
        cases = [
            (completed(8, "EXPECTED_ACK_RECEIVED\nIMAGE_PAYLOAD_SENT\n"), True),
            (subprocess.TimeoutExpired("mock-helper", 30,
                                       output=b"IMAGE_PAYLOAD_SENT\n"), True),
            (subprocess.TimeoutExpired("mock-helper", 30,
                                       output="IMAGE_PAYLOAD_SENT\n"), True),
            (subprocess.TimeoutExpired("mock-helper", 30), False),
        ]
        for result, transmitted in cases:
            with self.subTest(result=result):
                self.run.reset_mock()
                if isinstance(result, Exception):
                    self.run.side_effect = result
                else:
                    self.helper_result(result)
                response = core.feed_paper(TARGET, 8, send=True)
                self.run.assert_called_once()
                self.assertEqual(response["state"], "sent_unconfirmed")
                self.assertIs(response["transmitted"], transmitted)
                self.assertEqual(response["physical_result"], "unknown")
                command = self.run.call_args.args[0]
                self.assertEqual(bytes.fromhex(command[command.index("--hex") + 1]), INIT)
                self.assertEqual(bytes.fromhex(command[command.index("--then-hex") + 1]), feed_job(8))
                self.assertEqual(command[command.index("--expect-hex") + 1], "4F 4B")

    def test_failed_initialization_does_not_report_feed_as_transmitted_or_retry(self):
        self.helper_result(completed(7, "CHANNEL_OPENED\n", "ACK not confirmed"))
        result = core.feed_paper(TARGET, 80, send=True)
        self.run.assert_called_once()
        self.assertEqual(result["state"], "not_transmitted")
        self.assertFalse(result["transmitted"])
        self.assertEqual(result["physical_result"], "unknown")

    def test_feed_ack_confirms_command_but_not_paper_movement(self):
        self.helper_result(completed(0, "IMAGE_PAYLOAD_SENT\nFINAL_ACK_RECEIVED\n"))
        result = core.feed_paper(TARGET, send=True)
        self.assertEqual(result["state"], "acknowledged")
        self.assertTrue(result["transmitted"])
        self.assertEqual(result["physical_result"], "unknown")
        self.run.assert_called_once()


class DeviceSessionTests(OfflineControlsTestCase):
    def test_busy_session_blocks_all_device_entries_without_transport(self):
        # Separate opens must contend even in one process; mocking flock would
        # miss regressions in the shared path or acquisition flags.
        with core.device_session():
            for operation in (
                lambda: core.printer_status(TARGET),
                lambda: core.feed_paper(TARGET, send=True),
                lambda: core.print_image("unused.png", name=TARGET, send=True),
            ):
                with self.subTest(operation=operation):
                    with self.assertRaisesRegex(RuntimeError, "忙"):
                        operation()
            self.assertEqual(core.feed_paper(TARGET)["state"], "dry_run")
            self.assertEqual(core.print_image("unused.png", name=TARGET)["state"], "dry_run")
        self.run.assert_not_called()

    def test_transport_exception_releases_lock_for_a_different_entry(self):
        for operation in (
            lambda: core.feed_paper(TARGET, send=True),
            lambda: core.print_image("unused.png", name=TARGET, send=True),
            lambda: core.printer_status(TARGET),
        ):
            with self.subTest(operation=operation):
                self.run.reset_mock()
                self.run.side_effect = OSError("mock transport failure")
                with self.assertRaisesRegex(OSError, "mock transport failure"):
                    operation()
                self.run.assert_called_once()
                self.helper_result(completed(0, "FINAL_ACK_RECEIVED\n"))
                self.assertEqual(core.feed_paper(TARGET, send=True)["state"], "acknowledged")
                self.assertEqual(self.run.call_count, 2)


class StatusTests(OfflineControlsTestCase):
    def setUp(self):
        super().setUp()
        self.serial = self.enterContext(patch.object(mac_cli, "_find_serial_port", return_value=None))
        self.query_serial = self.enterContext(patch.object(
            mac_cli, "_query_rfid_serial", side_effect=AssertionError("unexpected serial query")
        ))

    def test_missing_helper_and_timeout_never_claim_connection_or_verified_media(self):
        for error, state in (
            (FileNotFoundError("mock-helper"), "unavailable"),
            (subprocess.TimeoutExpired("mock-helper", 20), "timeout_or_empty"),
        ):
            with self.subTest(error=error):
                self.run.reset_mock()
                self.run.side_effect = error
                result = core.printer_status(TARGET)
                self.assertFalse(result["connected"])
                self.assertEqual(result["rfid"], state)
                self.assertIsNot(result.get("signature"), True)
                self.assertNotIn("media", result)
                self.run.assert_called_once()
        self.serial.assert_not_called()
        self.query_serial.assert_not_called()

    def test_bad_signature_preserves_connected_status_without_claiming_verified_media(self):
        # Malformed base64 exercises the real signature rejection, without OpenSSL.
        packet = rfid_frame(b"w=15&h=30&u=%21%21%21")
        self.helper_result(completed(0, "RX 1: " + packet.hex(" ") + "\n"))
        result = core.printer_status(TARGET)
        self.assertTrue(result["connected"])
        self.assertEqual(result["rfid"], "tag")
        self.assertIsNone(result["signature"])
        self.assertEqual(result["media"]["w"], "15")
        # The only process call was the mocked Bluetooth query, not openssl.
        self.run.assert_called_once()

    def test_explicit_signature_failure_is_not_promoted_to_success(self):
        packet = rfid_frame(b"w=15&h=30&u=c2ln")
        self.helper_result(completed(0, "RX 1: " + packet.hex(" ") + "\n"))
        with patch.object(mac_rfid, "verify_signature", return_value=False) as verify:
            result = core.printer_status(TARGET)
        self.assertIs(result["signature"], False)
        verify.assert_called_once()

    def test_fragmented_status_packets_are_decoded_and_truncation_is_not_a_tag(self):
        packet = rfid_frame()
        for data, expected in ((packet, "tag"), (packet[:-1], "decode_error")):
            with self.subTest(expected=expected):
                chunks = [data[:1], data[1:3], data[3:15], data[15:]]
                output = "\n".join(f"RX {index}: {chunk.hex(' ')}"
                                   for index, chunk in enumerate(chunks, 1))
                self.helper_result(completed(0, output))
                result = core.printer_status(TARGET)
                self.assertEqual(result["rfid"], expected)
                if expected == "tag":
                    self.assertEqual(result["media"]["w"], "15")
                    self.assertIs(result["signature"], False)
        self.query_serial.assert_not_called()


class SerialTargetTests(OfflineControlsTestCase):
    def test_named_target_never_falls_back_to_an_unrelated_serial_device(self):
        with patch("glob.glob", return_value=["/dev/cu.Q1A-other"]) as glob, \
                patch.object(mac_cli.os.path, "exists", side_effect=lambda p: p == "/dev/cu.Q1A-other"):
            self.assertIsNone(mac_cli._find_serial_port(None, "missing-printer"))
            self.assertIsNone(mac_cli._find_serial_port(None, None))
        glob.assert_not_called()

    def test_exact_name_matches_are_deduplicated_and_ambiguous_names_rejected(self):
        with patch.object(mac_cli.os.path, "exists", return_value=True), \
                patch("glob.glob") as glob:
            self.assertEqual(mac_cli._find_serial_port(None, "Q1A-test"), "/dev/cu.Q1A-test")
            self.assertIsNone(mac_cli._find_serial_port(None, "Q1A test"))
            self.assertIsNone(mac_cli._find_serial_port(None, "Bluetooth-Incoming-Port"))
        glob.assert_not_called()

    def test_address_never_guesses_a_serial_port_from_a_unique_suffix(self):
        for address in ("AA:BB:CC:DD:EE:FF", "AA-BB-CC-DD-EE-FF"):
            with self.subTest(address=address), \
                    patch("glob.glob", return_value=["/dev/cu.OtherPrinter-EEFF"]) as glob, \
                    patch.object(mac_cli.os.path, "exists", return_value=True) as exists:
                self.assertIsNone(mac_cli._find_serial_port(address, None))
                self.assertIsNone(mac_cli._find_serial_port(address, "Q1A-test"))
                glob.assert_not_called()
                exists.assert_not_called()

    def test_serial_name_must_be_a_single_device_name(self):
        with patch.object(mac_cli.os.path, "exists", return_value=True) as exists:
            for name in ("../other", "/dev/cu.other", "folder/device"):
                with self.subTest(name=name):
                    self.assertIsNone(mac_cli._find_serial_port(None, name))
        exists.assert_not_called()

    def test_status_fallback_uses_same_target_kind_as_rfcomm(self):
        self.helper_result(completed(4, stderr="open failed"))
        for target, expected in (
            ("AA:BB:CC:DD:EE:FF", ("AA:BB:CC:DD:EE:FF", None)),
            ("AA-BB-CC-DD-EE-FF", ("AA-BB-CC-DD-EE-FF", None)),
            ("Q1A-test", (None, "Q1A-test")),
        ):
            with self.subTest(target=target), \
                    patch.object(mac_cli, "_find_serial_port", return_value=None) as find, \
                    patch.object(mac_cli, "_query_rfid_serial") as query:
                core.printer_status(target)
                find.assert_called_once_with(*expected)
                query.assert_not_called()

    def test_rfid_serial_waits_for_declared_length_across_fragmented_reads(self):
        packet = rfid_frame()
        chunks = [b"noise", packet[:1], packet[1:2], packet[2:8], packet[8:-1], packet[-1:]]
        with (
            patch.object(mac_cli.os, "open", return_value=123) as opened,
            patch.object(mac_cli.os, "close") as closed,
            patch("fcntl.fcntl"),
            patch.object(mac_cli.time, "sleep"),
            # A complete declared frame must end the loop before any timeout.
            patch.object(mac_cli.time, "time", side_effect=[0] * (len(chunks) + 1)
                         + [AssertionError("complete RFID frame did not stop the read loop")]),
            patch.object(mac_cli.select, "select", return_value=([123], [], [])),
            patch.object(mac_cli.os, "read", side_effect=chunks) as read,
            patch.object(mac_cli.os, "write", return_value=3) as write,
        ):
            result = mac_cli._query_rfid_serial("/dev/cu.mock", 1)
        opened.assert_called_once()
        closed.assert_called_once_with(123)
        write.assert_called_once_with(123, bytes.fromhex("1A 1F 02"))
        self.assertEqual(read.call_count, len(chunks))
        self.assertEqual(result, [b"noise" + packet])
        self.assertEqual(mac_rfid.parse_rfid_response(result[0]).fields["w"], "15")


class ControllerTests(OfflineControlsTestCase):
    def test_controller_records_exception_and_accepts_a_subsequent_operation(self):
        controller = PrinterController()
        with self.controller_worker() as release:
            def fail():
                if not release.wait(3):
                    raise TimeoutError("test did not release controller")
                raise RuntimeError("mock status failure")

            self.assertEqual(controller.start(TARGET, "status", fail)["phase"], "working")
        failed = controller.status()
        self.assertEqual(failed["phase"], "failed")
        self.assertIn("mock status failure", failed["message"])
        with self.controller_worker():
            controller.start(TARGET, "status", lambda: {"connected": False})
        self.assertEqual(controller.status()["phase"], "finished")
        self.assertEqual(controller.status()["result"], {"connected": False})
        self.assertNotIn("mock status failure", controller.status()["message"])


class BridgeControlTests(OfflineControlsTestCase):
    def setUp(self):
        super().setUp()
        model = CanvasModel()
        model.apply_template("姓名贴", swift_bridge.STICKERS)
        self.queue = PrintQueue()
        self.controller = PrinterController()
        self.enterContext(patch.multiple(
            swift_bridge, model=model, print_queue=self.queue,
            printer_controller=self.controller, view_rotation=0,
            _last_patch_at=0.0, _last_patch_identity=None, _element_clipboard=None,
        ))

    def apply(self, command, **args):
        return swift_bridge.apply({"command": command, "args": args})

    def test_background_status_allows_edit_and_undo_but_rejects_duplicate_device_work(self):
        entered = threading.Event()
        with self.controller_worker() as release:
            def query(target):
                entered.set()
                if not release.wait(3):
                    raise TimeoutError("test did not release status query")
                return {"connected": True, "rfid": "empty"}

            with patch.object(core, "printer_status", side_effect=query) as status, \
                    patch.object(core, "feed_paper") as feed, \
                    patch.object(self.queue, "enqueue") as enqueue:
                initial = self.apply("state")["state"]
                response = self.apply("checkPrinter", target=TARGET)
                self.assertEqual(response["deviceStatus"]["phase"], "working")
                self.assertTrue(entered.wait(3))
                progress = self.apply("deviceStatus")["deviceStatus"]
                self.assertEqual((progress["target"], progress["operation"]), (TARGET, "status"))
                progress["phase"] = "tampered"
                self.assertEqual(self.controller.status()["phase"], "working")
                edited = self.apply("patch", text="edit while query is blocked")["state"]
                selected = next(e for e in edited["elements"] if e["id"] == edited["selectedId"])
                self.assertEqual(selected["text"], "edit while query is blocked")
                self.assertEqual(self.apply("undo")["state"]["elements"], initial["elements"])
                for command in ("print", "feedPaper", "checkPrinter"):
                    with self.subTest(command=command), self.assertRaisesRegex(ValueError, "忙"):
                        self.apply(command, target=TARGET)
                status.assert_called_once_with(TARGET)
                feed.assert_not_called()
                enqueue.assert_not_called()
        terminal = self.apply("deviceStatus")["deviceStatus"]
        self.assertEqual(terminal["phase"], "finished")
        self.assertEqual(terminal["result"], {"connected": True, "rfid": "empty"})
        self.run.assert_not_called()

    def test_invalid_bridge_feed_does_not_start_a_worker_or_change_canvas(self):
        before = self.apply("state")["state"]
        with patch.object(self.controller, "start") as start, patch.object(core, "feed_paper") as feed:
            for dots in INVALID_DOTS:
                with self.subTest(dots=dots), self.assertRaises(ValueError):
                    self.apply("feedPaper", target=TARGET, dots=dots)
            start.assert_not_called()
            feed.assert_not_called()
        self.assertEqual(self.apply("state")["state"], before)
        self.run.assert_not_called()

    def test_bridge_feed_uses_one_background_send_with_default_dots(self):
        with patch.object(core, "feed_paper", return_value={"state": "sent_unconfirmed"}) as feed:
            with self.controller_worker():
                response = self.apply("feedPaper", target=TARGET)
                self.assertEqual(response["deviceStatus"]["operation"], "feed")
            feed.assert_called_once_with(TARGET, 8, send=True)
        self.assertEqual(self.controller.status()["result"]["state"], "sent_unconfirmed")

    def test_idle_cancel_preserves_canvas_history_and_device_state(self):
        self.apply("patch", text="retain this edit")
        self.apply("copy")
        before = self.apply("state")["state"]
        clipboard = swift_bridge._element_clipboard.copy()
        queue = self.queue.status()
        device = self.controller.status()
        with patch.object(core, "feed_paper") as feed, patch.object(core, "printer_status") as status:
            for _ in range(2):
                self.assertEqual(self.apply("cancelPrint"), {"printStatus": queue})
            feed.assert_not_called()
            status.assert_not_called()
        self.assertEqual(self.apply("state")["state"], before)
        self.assertEqual(swift_bridge._element_clipboard, clipboard)
        self.assertEqual(self.controller.status(), device)
        self.run.assert_not_called()

    def test_bridge_print_defaults_to_density_one_and_rejects_invalid_types(self):
        with patch.object(self.queue, "enqueue") as enqueue:
            self.apply("print", target=TARGET)
            self.assertEqual(enqueue.call_args.kwargs["density"], 1)
            enqueue.reset_mock()
            for density in INVALID_DENSITIES:
                with self.subTest(density=density), self.assertRaises(ValueError):
                    self.apply("print", target=TARGET, density=density)
            enqueue.assert_not_called()
        self.run.assert_not_called()


class DefaultDensityTests(OfflineControlsTestCase):
    def test_captured_default_and_invalid_types(self):
        self.assertEqual(INIT, DEFAULT_INIT)
        self.assertEqual(density_command(), DEFAULT_INIT)
        self.assertEqual(density_command(1), DEFAULT_INIT)
        for density in INVALID_DENSITIES:
            with self.subTest(density=density):
                with self.assertRaises(ValueError):
                    density_command(density)
                with self.assertRaises(ValueError):
                    core.print_image("unused.png", name=TARGET, density=density, send=True)
        self.run.assert_not_called()

    def test_core_print_passes_default_density_to_cli(self):
        self.helper_result(completed(0, "FINAL_ACK_RECEIVED\n"))
        core.print_image("unused.png", name=TARGET, send=True)
        self.run.assert_called_once()
        command = self.run.call_args.args[0]
        self.assertEqual(command[command.index("--density") + 1], "1")

    def test_rfcomm_and_direct_serial_print_use_identical_default_init_bytes(self):
        job = build_image_job(bytes(12 * 224))
        self.helper_result(completed(0, "FINAL_ACK_RECEIVED\n"))
        with patch.object(mac_cli, "image_job", return_value=job), \
                patch.object(mac_cli, "SPP") as helper, \
                contextlib.redirect_stdout(io.StringIO()):
            helper.is_file.return_value = True
            self.assertEqual(mac_cli.print_image(None, TARGET, 1, 1, Path("unused.png"), True), 0)
        self.run.assert_called_once()
        command = self.run.call_args.args[0]
        rfcomm_init = bytes.fromhex(command[command.index("--hex") + 1])
        self.assertEqual(bytes.fromhex(command[command.index("--then-hex") + 1]), job)
        self.assertEqual(command[command.index("--expect-hex") + 1], "4F 4B")

        with (
            patch.object(mac_cli.os, "open", return_value=123),
            patch.object(mac_cli.os, "close") as close,
            patch("fcntl.fcntl"),
            patch.object(mac_cli.time, "sleep"),
            patch.object(mac_cli.time, "time", side_effect=[0, 0, 0, 0, 100]),
            patch.object(mac_cli.select, "select", return_value=([123], [], [])),
            patch.object(mac_cli.os, "read", side_effect=[b"OK", b"OK"]),
            patch.object(mac_cli.os, "write", side_effect=lambda fd, data: len(data)) as write,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(mac_cli._send_via_serial_port("/dev/cu.mock", job, 1), 0)
        self.assertEqual(write.call_args_list, [call(123, rfcomm_init), call(123, job[:2048]),
                                              call(123, job[2048:])])
        self.assertEqual(rfcomm_init, DEFAULT_INIT)
        close.assert_called_once_with(123)


if __name__ == "__main__":
    unittest.main()
