import base64
import io
import unittest
from unittest.mock import patch

from PIL import Image

from labelprinter import swift_bridge
from labelprinter.canvas_model import CanvasModel, ShapeElement, TextElement
from labelprinter.counter_sequence import CounterSequence


def apply(command, **args):
    return swift_bridge.apply({"command": command, "args": args})


def pixels(png):
    with Image.open(io.BytesIO(png)) as image:
        return image.size, image.tobytes()


class CounterPrintingTests(unittest.TestCase):
    def setUp(self):
        self.canvas = CanvasModel()
        model = patch.object(swift_bridge, "model", self.canvas)
        model.start()
        self.addCleanup(model.stop)

    def test_sequence_formats_and_boundaries(self):
        for settings, expected in [
            ({}, ["1", "2", "3"]),
            ({"start": "007", "step": 2, "descending": True}, ["007", "005", "003"]),
            ({"start": "1", "descending": True}, ["1", "0", "-1"]),
            ({"mode": "letters", "start": "Y"}, ["Y", "Z", "AA"]),
            ({"mode": "letters", "start": "ab", "descending": True}, ["ab", "aa", "z"]),
        ]:
            with self.subTest(settings=settings):
                counter = CounterSequence.from_dict(settings)
                self.assertEqual([counter.value_at(index) for index in range(3)], expected)
        for settings in ({"start": "ABC"}, {"step": 0}, {"step": True}, {"mode": "letters", "start": "aB"}):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                CounterSequence.from_dict(settings)

    def test_batch_preview_supports_independent_counters_and_rejects_underflow(self):
        first = apply("addCounter")["state"]["selectedId"]
        second = apply("addCounter")["state"]["selectedId"]
        overrides = {
            first: {"mode": "number", "start": "7", "descending": True},
            second: {"mode": "letters", "start": "X"},
        }
        preview = apply("batchPreview", count=4, counters=overrides)["counters"]
        self.assertEqual(preview, [
            {"id": first, "examples": ["7", "6", "5", "4"], "last": "4"},
            {"id": second, "examples": ["X", "Y", "Z", "AA"], "last": "AA"},
        ])
        overrides[second] = {"mode": "letters", "start": "B", "descending": True}
        with patch.object(swift_bridge.print_queue, "enqueue") as enqueue:
            with self.assertRaisesRegex(ValueError, "超出 A"):
                apply("print", target="test", count=3, counters=overrides)
            enqueue.assert_not_called()

    def test_batch_renders_each_copy_from_frozen_design_without_editing_it(self):
        item = apply("addCounter")["state"]["selectedId"]
        apply("patch", elementId=item, font_size=24, bold=True)
        with patch.object(swift_bridge.print_queue, "enqueue") as enqueue:
            apply("print", target="test", count=3, counters={item: {"mode": "letters", "start": "Z"}})
            target, count, render = enqueue.call_args.args
        self.assertEqual((target, count), ("test", 3))
        self.assertEqual(self.canvas.get_selected().text, "1")

        apply("patch", elementId=item, counter={"start": "77"}, x=70, font_size=18)
        for index, value in enumerate(["Z", "AA", "AB"]):
            expected = CanvasModel()
            expected.add_element(TextElement(value, x=20, y=30, font_size=24, bold=True))
            raster = expected.render_native_raster()
            self.assertEqual(pixels(render(index)), (raster.size, raster.tobytes()))
        self.assertEqual(self.canvas.get_selected().text, "77")

    def test_counter_survives_replace_duplicate_and_undo(self):
        item = apply("addCounter")["state"]["selectedId"]
        saved = apply("patch", elementId=item, counter={
            "mode": "letters", "start": "D", "step": 2, "descending": True,
        }, rotation=90)["state"]
        replaced = apply("replace", state=saved)["state"]
        self.assertEqual(replaced["elements"], saved["elements"])
        duplicated = apply("duplicate")["state"]
        self.assertEqual(duplicated["elements"][-1]["counter"], saved["elements"][0]["counter"])
        self.assertEqual(apply("undo")["state"]["elements"], saved["elements"])

    def test_calibration_moves_content_before_clipping_and_preview_matches_print(self):
        item = ShapeElement("filled_rect", x=-5, y=5, w=2, h=3)
        self.canvas.add_element(item)
        baseline = self.canvas.render_native_raster().rotate(-90, expand=True)
        self.assertEqual(baseline.getextrema(), (255, 255))
        preview_data = apply("calibrationPreview", offsetX=8, offsetY=2)["calibrationPreview"]
        with patch.object(swift_bridge.print_queue, "enqueue") as enqueue:
            apply("print", target="test", count=2, offsetX=8, offsetY=2)
            png = enqueue.call_args.args[2]
        with Image.open(io.BytesIO(png)) as raster:
            self.assertEqual(raster.size, (96, 224))
            landscape = raster.rotate(-90, expand=True)
        self.assertEqual(landscape.getpixel((4, 8)), 0)
        self.assertEqual(landscape.getpixel((4, 6)), 255)
        self.assertEqual(pixels(base64.b64decode(preview_data)), (landscape.size, landscape.tobytes()))
        self.assertEqual((item.x, item.y), (-5, 5))

    def test_calibration_is_captured_for_every_counter_copy(self):
        apply("addCounter")
        with patch.object(swift_bridge.print_queue, "enqueue") as enqueue:
            apply("print", target="test", count=3, offsetX=-6, offsetY=4)
            render = enqueue.call_args.args[2]
            with self.assertRaisesRegex(ValueError, "校正"):
                apply("print", target="test", count=3, offsetX=31)
            enqueue.assert_called_once()
        for index in range(3):
            expected = CanvasModel()
            expected.add_element(TextElement(str(index + 1), x=14, y=34))
            raster = expected.render_native_raster()
            self.assertEqual(pixels(render(index)), (raster.size, raster.tobytes()))
