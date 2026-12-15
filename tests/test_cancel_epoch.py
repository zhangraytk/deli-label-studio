import unittest
from unittest.mock import patch

from labelprinter import swift_bridge
from labelprinter.print_queue import PrintQueue


class CancelEpochTests(unittest.TestCase):
    def setUp(self):
        self.queue = PrintQueue()
        self.enterContext(patch.object(swift_bridge, "print_queue", self.queue))
        self.enterContext(patch.object(swift_bridge, "_print_epoch", 0))

    def apply(self, command, **args):
        return swift_bridge.apply({"command": command, "args": args})

    def test_cancel_invalidates_frontend_submissions_that_have_not_reached_queue(self):
        self.apply("cancelPrint", epoch=1)
        with patch.object(self.queue, "enqueue") as enqueue:
            with self.assertRaisesRegex(ValueError, "已取消"):
                self.apply("print", target="example-printer", epoch=0)
            enqueue.assert_not_called()
            self.apply("print", target="example-printer", epoch=1)
            enqueue.assert_called_once()

    def test_stale_cancel_cannot_cancel_newer_queue(self):
        self.apply("cancelPrint", epoch=2)
        with patch.object(self.queue, "cancel") as cancel:
            with self.assertRaisesRegex(ValueError, "已过期"):
                self.apply("cancelPrint", epoch=1)
            cancel.assert_not_called()

    def test_unverified_density_cannot_be_sent_from_bridge(self):
        with patch.object(self.queue, "enqueue") as enqueue:
            for value in (0, 2, True, 1.0):
                with self.subTest(value=value), self.assertRaises(ValueError):
                    self.apply("print", target="example-printer", density=value)
            enqueue.assert_not_called()
