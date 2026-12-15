import threading
import time
import unittest
from unittest.mock import patch

from labelprinter.print_queue import PrintQueue


def outcome(code, *, transmitted=False, events=()):
    return {
        "state": "acknowledged" if code == 0 else "unconfirmed",
        "transport_exit_code": code,
        "transmitted": transmitted,
        "events": events,
    }


class PrintQueueTests(unittest.TestCase):
    def setUp(self):
        self.queue = PrintQueue()
        self.queue.RECONNECT_INTERVAL = 0
        self.queue.FD01_INITIAL_DELAY = 0
        self.queue.FD01_RETRY_PENALTY = 0

    def wait_for_phase(self, phase):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            status = self.queue.status()
            if status["phase"] == phase:
                return status
            time.sleep(0.01)
        self.fail(f"Expected {phase}, got {self.queue.status()}")

    def test_batch_and_rapid_submission_share_worker_and_keep_original_raster(self):
        entered = threading.Event()
        release = threading.Event()
        sent = []

        def send(path, *, address, **kwargs):
            sent.append((address, path.read_bytes()))
            entered.set()
            if not release.wait(3):
                raise TimeoutError("test did not release transport")
            return outcome(0)

        with patch("labelprinter.print_queue.core.print_image", side_effect=send):
            self.queue.enqueue("first", 2, b"first raster")
            try:
                self.assertTrue(entered.wait(3))
                self.queue.enqueue("second", 1, b"second raster")
                progress = self.queue.status()
                self.assertEqual((progress["total"], progress["confirmed"], progress["queued"]), (3, 0, 2))
                self.assertEqual(progress["phase"], "sending")
                self.assertEqual(len(sent), 1)
            finally:
                release.set()
            progress = self.wait_for_phase("finished")

        self.assertEqual(progress["confirmed"], 3)
        self.assertEqual(sent, [("first", b"first raster")] * 2 + [("second", b"second raster")])

    def test_retries_only_before_image_and_preserves_partial_progress(self):
        with patch("labelprinter.print_queue.core.print_image", side_effect=[
            outcome(0), outcome(7), outcome(0), outcome(8, transmitted=True),
        ]) as send:
            self.queue.enqueue("printer", 4, b"raster")
            progress = self.wait_for_phase("failed")

        self.assertEqual(send.call_count, 4)
        self.assertEqual((progress["total"], progress["confirmed"], progress["queued"]), (4, 2, 0))
        self.assertEqual((progress["unconfirmed"], progress["cancelled"]), (1, 1))
        self.assertIn("检查实际出纸", progress["message"])
        self.assert_terminal_counts(progress)

    def test_variable_raster_is_rendered_once_per_copy_and_reused_for_retry(self):
        payloads = []
        outcomes = iter([outcome(7), outcome(0), outcome(0)])

        def send(path, **kwargs):
            payloads.append(path.read_bytes())
            return next(outcomes)

        with patch("labelprinter.print_queue.core.print_image", side_effect=send):
            rendered = []

            def render(index):
                rendered.append(index)
                self.assertEqual(self.queue.status()["phase"], "preparing")
                return str(index + 1).encode()

            self.queue.enqueue("printer", 2, render)
            self.assertEqual(self.wait_for_phase("finished")["confirmed"], 2)

        self.assertEqual(rendered, [0, 1])
        self.assertEqual(payloads, [b"1", b"1", b"2"])

    def test_fd01_after_image_advances_batch_without_retrying_that_copy(self):
        fd01 = dict(outcome(8, transmitted=True, events=["FD01"]), image_sent_with_fd01=True)
        with patch("labelprinter.print_queue.core.print_image", side_effect=[fd01, outcome(0)]) as send:
            self.queue.enqueue("printer", 2, b"raster")
            result = self.wait_for_phase("finished")
        self.assertEqual(send.call_count, 2)
        self.assertEqual((result["confirmed"], result["unconfirmed"]), (1, 1))

    def test_fd01_before_image_waits_and_retries_without_advancing_batch(self):
        self.queue = PrintQueue()
        with patch.object(self.queue._cancel_requested, "wait", return_value=False) as wait, patch("labelprinter.print_queue.monotonic", return_value=100), patch(
            "labelprinter.print_queue.core.print_image",
            side_effect=[outcome(7, events=["FD01"]), outcome(4), outcome(0), outcome(0)],
        ) as send:
            self.queue.enqueue("printer", 2, b"raster")
            result = self.wait_for_phase("finished")
        self.assertEqual(send.call_count, 4)
        self.assertEqual([call.args[0] for call in wait.call_args_list], [0, 1, 1.5, 0.5])
        self.assertEqual((result["confirmed"], result["unconfirmed"]), (2, 0))

    def test_fd01_backoff_carries_to_next_copy_then_resets_after_confirmation(self):
        self.queue = PrintQueue()
        fd01 = dict(outcome(8, transmitted=True, events=["FD01"]), image_sent_with_fd01=True)
        with patch.object(self.queue._cancel_requested, "wait", return_value=False) as wait, patch("labelprinter.print_queue.monotonic", return_value=100), patch(
            "labelprinter.print_queue.core.print_image",
            side_effect=[outcome(0), fd01, outcome(4), outcome(7), outcome(0), outcome(0)],
        ):
            self.queue.enqueue("printer", 4, b"raster")
            result = self.wait_for_phase("finished")
        self.assertEqual([call.args[0] for call in wait.call_args_list], [0, 0.5, 1, 1.5, 2, 0.5])
        self.assertEqual((result["confirmed"], result["unconfirmed"]), (3, 1))

    def assert_terminal_counts(self, status):
        self.assertEqual(status["queued"], 0)
        self.assertEqual(
            status["total"],
            status["confirmed"] + status["unconfirmed"] + status["cancelled"],
        )

    def test_cancel_in_flight_preserves_result_and_rejects_enqueue_until_terminal(self):
        fd01 = dict(outcome(8, transmitted=True, events=["FD01"]), image_sent_with_fd01=True)
        cases = [
            (outcome(0), 1, 0, 4),
            (fd01, 0, 1, 4),
            (outcome(8, transmitted=True), 0, 1, 4),
            (outcome(8), 0, 1, 4),
            (outcome(7, events=["FD01"]), 0, 0, 5),
            (TimeoutError("unknown transport result"), 0, 1, 4),
        ]
        for result, confirmed, unconfirmed, cancelled in cases:
            with self.subTest(result=result):
                self.setUp()
                entered = threading.Event()
                release = threading.Event()

                def send(*args, **kwargs):
                    entered.set()
                    if not release.wait(3):
                        raise TimeoutError("test did not release transport")
                    if isinstance(result, Exception):
                        raise result
                    return result

                with patch("labelprinter.print_queue.core.print_image", side_effect=send) as transport:
                    self.queue.enqueue("printer", 3, b"raster")
                    try:
                        self.assertTrue(entered.wait(3))
                        self.queue.enqueue("second", 2, b"second raster")
                        self.queue.cancel()
                        progress = self.queue.status()
                        self.assertEqual(progress["phase"], "cancelling")
                        self.assertEqual((progress["total"], progress["cancelled"], progress["queued"]), (5, 4, 0))
                        self.assertEqual((progress["confirmed"], progress["unconfirmed"]), (0, 0))
                        self.queue.cancel()
                        self.assertEqual(self.queue.status(), progress)
                        with self.assertRaises(RuntimeError):
                            self.queue.enqueue("new", 1, b"new raster")
                        self.assertEqual(self.queue.status(), progress)
                        self.assertEqual(transport.call_count, 1)
                    finally:
                        release.set()
                        terminal = self.wait_for_phase("cancelled")
                self.assertEqual(transport.call_count, 1)
                self.assertEqual((terminal["confirmed"], terminal["unconfirmed"], terminal["cancelled"]),
                                 (confirmed, unconfirmed, cancelled))
                self.assert_terminal_counts(terminal)
                self.queue.cancel()
                self.assertEqual(self.queue.status(), terminal)

    def test_cancel_while_waiting_wakes_backoff_and_cancels_current_copy(self):
        entered = threading.Event()
        self.queue.RECONNECT_INTERVAL = 60
        original_wait = self.queue._cancel_requested.wait

        def wait(delay):
            if delay > 0:
                entered.set()
            return original_wait(delay)

        with patch.object(self.queue._cancel_requested, "wait", side_effect=wait), patch(
            "labelprinter.print_queue.core.print_image", return_value=outcome(0)
        ) as send:
            self.queue.enqueue("printer", 3, b"raster")
            try:
                self.assertTrue(entered.wait(3))
                self.assertEqual(self.queue.status()["phase"], "waiting")
            finally:
                self.queue.cancel()
                terminal = self.wait_for_phase("cancelled")
        self.assertEqual(send.call_count, 1)
        self.assertEqual((terminal["confirmed"], terminal["cancelled"]), (1, 2))
        self.assert_terminal_counts(terminal)

    def test_cancel_during_fd01_recovery_wait_does_not_retry(self):
        entered = threading.Event()
        self.queue.FD01_INITIAL_DELAY = 60
        original_wait = self.queue._cancel_requested.wait

        def wait(delay):
            if delay > 0:
                entered.set()
            return original_wait(delay)

        with patch.object(self.queue._cancel_requested, "wait", side_effect=wait), patch(
            "labelprinter.print_queue.core.print_image", return_value=outcome(7, events=["FD01"])
        ) as send:
            self.queue.enqueue("printer", 2, b"raster")
            try:
                self.assertTrue(entered.wait(3))
            finally:
                self.queue.cancel()
                terminal = self.wait_for_phase("cancelled")
        self.assertEqual(send.call_count, 1)
        self.assertEqual((terminal["confirmed"], terminal["unconfirmed"], terminal["cancelled"]), (0, 0, 2))
        self.assert_terminal_counts(terminal)

    def test_cancel_after_wait_returns_is_checked_before_send(self):
        entered = threading.Event()
        release = threading.Event()

        def wait(delay):
            entered.set()
            self.assertTrue(release.wait(3))
            return False

        with patch.object(self.queue._cancel_requested, "wait", side_effect=wait), patch(
            "labelprinter.print_queue.core.print_image"
        ) as send:
            self.queue.enqueue("printer", 1, b"raster")
            try:
                self.assertTrue(entered.wait(3))
                self.queue.cancel()
                self.assertEqual(self.queue.status()["cancelled"], 1)
            finally:
                release.set()
                terminal = self.wait_for_phase("cancelled")
        send.assert_not_called()
        self.assert_terminal_counts(terminal)

    def test_cancel_during_render_stops_current_and_later_copies(self):
        for fails in (False, True):
            with self.subTest(render_fails=fails):
                self.setUp()
                entered = threading.Event()
                release = threading.Event()
                rendered = []

                def render(index):
                    rendered.append(index)
                    entered.set()
                    self.assertTrue(release.wait(3))
                    if fails:
                        raise ValueError("render failed")
                    return b"raster"

                with patch("labelprinter.print_queue.core.print_image") as send:
                    self.queue.enqueue("printer", 3, render)
                    try:
                        self.assertTrue(entered.wait(3))
                        self.assertEqual(self.queue.status()["phase"], "preparing")
                        self.queue.cancel()
                        self.assertEqual(self.queue.status()["phase"], "cancelling")
                        self.assertEqual(self.queue.status()["cancelled"], 3)
                        with self.assertRaises(RuntimeError):
                            self.queue.enqueue("new", 1, b"raster")
                    finally:
                        release.set()
                        terminal = self.wait_for_phase("cancelled")
                send.assert_not_called()
                self.assertEqual(rendered, [0])
                self.assert_terminal_counts(terminal)

    def test_cancel_then_new_batch_resets_counts_and_preserves_reconnect_delay(self):
        entered = threading.Event()
        release = threading.Event()

        def send(*args, **kwargs):
            entered.set()
            self.assertTrue(release.wait(3))
            return outcome(0)

        self.queue.RECONNECT_INTERVAL = 0.5
        with patch("labelprinter.print_queue.monotonic", return_value=100), patch.object(
            self.queue._cancel_requested, "wait", return_value=False
        ) as wait, patch("labelprinter.print_queue.core.print_image", side_effect=send) as transport:
            self.queue.enqueue("printer", 2, b"old")
            try:
                self.assertTrue(entered.wait(3))
                self.queue.cancel()
            finally:
                release.set()
                old = self.wait_for_phase("cancelled")
            self.assertEqual((old["confirmed"], old["cancelled"]), (1, 1))
            self.queue.enqueue("new", 1, b"new")
            new = self.wait_for_phase("finished")
        self.assertEqual(transport.call_count, 2)
        self.assertEqual([call.args[0] for call in wait.call_args_list], [0, 0.5])
        self.assertEqual((new["total"], new["confirmed"], new["unconfirmed"], new["cancelled"]), (1, 1, 0, 0))
        self.assert_terminal_counts(new)

    def test_unknown_results_fail_without_retry_and_are_unconfirmed(self):
        for result in (outcome(8), outcome(8, transmitted=True), outcome(7, transmitted=True), TimeoutError("lost result")):
            with self.subTest(result=result):
                self.setUp()
                with patch("labelprinter.print_queue.core.print_image", side_effect=[result]) as send:
                    self.queue.enqueue("printer", 2, b"raster")
                    terminal = self.wait_for_phase("failed")
                self.assertEqual(send.call_count, 1)
                self.assertEqual((terminal["unconfirmed"], terminal["cancelled"]), (1, 1))
                self.assert_terminal_counts(terminal)

    def test_safe_retry_exhaustion_and_known_unsent_failures_are_not_unconfirmed(self):
        for results in ([outcome(4)] * self.queue.READY_ATTEMPTS, [outcome(2)], [outcome(3)]):
            with self.subTest(results=results):
                self.setUp()
                with patch("labelprinter.print_queue.core.print_image", side_effect=results) as send:
                    self.queue.enqueue("printer", 2, b"raster")
                    terminal = self.wait_for_phase("failed")
                self.assertEqual(send.call_count, len(results))
                self.assertEqual((terminal["unconfirmed"], terminal["cancelled"]), (0, 2))
                self.assert_terminal_counts(terminal)

    def test_cancel_idle_and_finished_is_idempotent(self):
        idle = self.queue.status()
        self.queue.cancel()
        self.queue.cancel()
        self.assertEqual(self.queue.status(), idle)
        with patch("labelprinter.print_queue.core.print_image", return_value=outcome(0)):
            self.queue.enqueue("printer", 1, b"raster")
            terminal = self.wait_for_phase("finished")
        self.queue.cancel()
        self.queue.cancel()
        self.assertEqual(self.queue.status(), terminal)

    def test_invalid_count_and_target_are_rejected_without_starting_worker(self):
        invalid = [("printer", count) for count in (True, False, 0, -1, 100, 1.5, "2", None)]
        invalid += [(target, 1) for target in (None, "", " \t\n", 123, b"printer")]
        initial = self.queue.status()
        with patch("labelprinter.print_queue.Thread") as thread:
            for target, count in invalid:
                with self.subTest(target=target, count=count):
                    with self.assertRaises(ValueError):
                        self.queue.enqueue(target, count, b"raster")
                    self.assertEqual(self.queue.status(), initial)
                    self.assertEqual(len(self.queue._jobs), 0)
        thread.assert_not_called()

    def test_invalid_enqueue_does_not_change_active_batch(self):
        entered = threading.Event()
        release = threading.Event()

        def send(*args, **kwargs):
            entered.set()
            self.assertTrue(release.wait(3))
            return outcome(0)

        with patch("labelprinter.print_queue.core.print_image", side_effect=send) as transport:
            self.queue.enqueue("printer", 1, b"raster")
            try:
                self.assertTrue(entered.wait(3))
                initial = self.queue.status()
                for target, count in (("printer", 0), ("", 1), (None, 1), ("printer", True)):
                    with self.subTest(target=target, count=count):
                        with self.assertRaises(ValueError):
                            self.queue.enqueue(target, count, b"raster")
                        self.assertEqual(self.queue.status(), initial)
            finally:
                release.set()
                terminal = self.wait_for_phase("finished")
        self.assertEqual(transport.call_count, 1)
        self.assert_terminal_counts(terminal)

    def test_density_is_snapshotted_per_job_and_preserved_for_safe_retry(self):
        entered = threading.Event()
        release = threading.Event()
        sent = []
        results = iter([outcome(7), outcome(0), outcome(0), outcome(0), outcome(0)])

        def send(path, *, address, density, **kwargs):
            sent.append((address, path.read_bytes(), density))
            entered.set()
            self.assertTrue(release.wait(3))
            return next(results)

        with patch("labelprinter.print_queue.core.print_image", side_effect=send):
            self.queue.enqueue("first", 2, b"first", density=1)
            try:
                self.assertTrue(entered.wait(3))
                self.queue.enqueue("second", 1, b"second", density=1)
                self.queue.enqueue("default", 1, b"default")
                self.assertEqual(self.queue.status()["total"], 4)
            finally:
                release.set()
                terminal = self.wait_for_phase("finished")
        self.assertEqual(sent, [("first", b"first", 1)] * 3 + [
            ("second", b"second", 1), ("default", b"default", 1),
        ])
        self.assertEqual(terminal["confirmed"], 4)
        self.assert_terminal_counts(terminal)

    def test_invalid_density_is_rejected_without_mutation_or_worker(self):
        initial = self.queue.status()
        with patch("labelprinter.print_queue.Thread") as thread:
            for density in (True, False, -1, 0, 2, 3, 1.0, "1", None):
                with self.subTest(density=density):
                    with self.assertRaises(ValueError):
                        self.queue.enqueue("printer", 1, b"raster", density=density)
                    self.assertEqual(self.queue.status(), initial)
                    self.assertEqual(len(self.queue._jobs), 0)
            with self.assertRaises(TypeError):
                self.queue.enqueue("printer", 1, b"raster", 2)
        thread.assert_not_called()

    def test_cancel_keeps_already_confirmed_and_unconfirmed_counts(self):
        entered = threading.Event()
        release = threading.Event()
        fd01 = dict(outcome(8, transmitted=True, events=["FD01"]), image_sent_with_fd01=True)
        results = iter([outcome(0), fd01, outcome(0)])

        def send(*args, **kwargs):
            result = next(results)
            if self.queue.status()["confirmed"] + self.queue.status()["unconfirmed"] == 2:
                entered.set()
                self.assertTrue(release.wait(3))
            return result

        with patch("labelprinter.print_queue.core.print_image", side_effect=send) as transport:
            self.queue.enqueue("printer", 4, b"raster")
            try:
                self.assertTrue(entered.wait(3))
                self.queue.cancel()
                progress = self.queue.status()
                self.assertEqual((progress["confirmed"], progress["unconfirmed"], progress["cancelled"]), (1, 1, 1))
            finally:
                release.set()
                terminal = self.wait_for_phase("cancelled")
        self.assertEqual(transport.call_count, 3)
        self.assertEqual((terminal["confirmed"], terminal["unconfirmed"], terminal["cancelled"]), (2, 1, 1))
        self.assert_terminal_counts(terminal)

    def test_cancel_before_worker_takes_job_cancels_entire_batch(self):
        with patch("labelprinter.print_queue.Thread") as thread, patch(
            "labelprinter.print_queue.core.print_image"
        ) as send:
            self.queue.enqueue("printer", 99, b"raster")
            self.queue.cancel()
            self.queue.cancel()
            self.assertEqual(self.queue.status()["cancelled"], 99)
            thread.call_args.kwargs["target"]()
            terminal = self.queue.status()
        self.assertEqual(terminal["phase"], "cancelled")
        send.assert_not_called()
        self.assert_terminal_counts(terminal)
