from __future__ import annotations

import io
import json
import subprocess
import unittest
from unittest.mock import patch
from pathlib import Path
from PIL import Image

from labelprinter.canvas_model import (
    CANVAS_HEIGHT,
    CANVAS_WIDTH,
    CanvasModel,
    ImageElement,
    ShapeElement,
    StickerElement,
    TextElement,
    get_font,
)
from labelprinter.core import scan_printers


class CanvasModelTests(unittest.TestCase):
    def setUp(self) -> None:
        self.model = CanvasModel(width=CANVAS_WIDTH, height=CANVAS_HEIGHT)

    def test_initial_state(self) -> None:
        self.assertEqual(self.model.width, 224)
        self.assertEqual(self.model.height, 96)
        self.assertEqual(len(self.model.elements), 0)
        self.assertIsNone(self.model.selected_id)

    def test_text_element_rendering_and_inversion(self) -> None:
        elem = TextElement("你好 Deli", x=10, y=10, font_size=18, bold=True, invert=True)
        self.model.add_element(elem)
        self.assertEqual(self.model.selected_id, elem.id)

        # Render native raster
        raster = self.model.render_native_raster()
        # Rotation 90 degrees produces 96x224
        self.assertEqual(raster.size, (96, 224))
        self.assertEqual(raster.mode, "L")
        self.assertLess(min(raster.getdata()), 255)

    def test_vertical_text_layout(self) -> None:
        elem = TextElement("上下排版", x=10, y=10, font_size=16, vertical=True)
        self.model.add_element(elem)
        raster = self.model.render_native_raster()
        self.assertEqual(raster.size, (96, 224))

    def test_symbol_sticker_rendering(self) -> None:
        sticker = StickerElement(symbol="⭐", name="star", x=15, y=15, size=40)
        self.model.add_element(sticker)
        raster = self.model.render_native_raster()
        self.assertEqual(raster.size, (96, 224))

    def test_shapes_rendering(self) -> None:
        frame = ShapeElement("rounded_rect", x=2, y=2, w=220, h=92, line_width=2, radius=6)
        divider = ShapeElement("divider_h", x=10, y=48, w=204, h=2, line_width=1)
        self.model.add_element(frame)
        self.model.add_element(divider)
        raster = self.model.render_native_raster()
        self.assertEqual(raster.size, (96, 224))

    def test_undo_and_redo(self) -> None:
        elem1 = TextElement("第一行", x=5, y=5)
        self.model.add_element(elem1)
        self.assertEqual(len(self.model.elements), 1)

        elem2 = TextElement("第二行", x=5, y=30)
        self.model.add_element(elem2)
        self.assertEqual(len(self.model.elements), 2)

        # Undo adding elem2
        self.assertTrue(self.model.undo())
        self.assertEqual(len(self.model.elements), 1)
        self.assertEqual(self.model.elements[0].text, "第一行")

        # Redo adding elem2
        self.assertTrue(self.model.redo())
        self.assertEqual(len(self.model.elements), 2)

    def test_undo_redo_restore_paper_and_selection(self) -> None:
        first = TextElement("第一行", x=5, y=5)
        self.model.add_element(first)
        self.model.selected_id = first.id
        self.model.set_paper_spec("自定义", 180, 80, 24, 12, "continuous")
        second = TextElement("第二行", x=10, y=20)
        self.model.add_element(second)
        self.model.selected_id = first.id

        self.assertTrue(self.model.undo())
        self.assertEqual((self.model.width, self.model.height), (180, 80))
        self.assertEqual(self.model.selected_id, first.id)
        self.assertEqual([element.id for element in self.model.elements], [first.id])
        self.assertTrue(self.model.undo())
        self.assertEqual((self.model.width, self.model.height, self.model.paper_name), (224, 96, "15 × 30 mm"))
        self.assertEqual(self.model.selected_id, first.id)
        self.assertTrue(self.model.redo())
        self.assertEqual((self.model.width, self.model.height, self.model.paper_type), (180, 80, "continuous"))
        self.assertEqual(self.model.selected_id, first.id)
        self.assertTrue(self.model.redo())
        self.assertEqual(self.model.selected_id, first.id)
        self.assertEqual([element.id for element in self.model.elements], [first.id, second.id])

    def test_rotated_visual_bbox_hit_and_center(self) -> None:
        elem = TextElement("rotate", x=20, y=20, font_size=12)
        elem.w, elem.h, elem.rotation = 60, 20, 45
        self.model.add_element(elem)
        bx1, by1, bx2, by2 = elem.bbox()
        self.assertGreater(bx1, elem.x - 1)
        self.assertLess(bx2, elem.x + elem.w + 1)
        self.assertIs(self.model.hit_test((bx1 + bx2) / 2, (by1 + by2) / 2), elem)
        self.assertTrue(self.model.center_selected_horizontal())
        self.assertTrue(self.model.center_selected_vertical())
        bx1, by1, bx2, by2 = elem.bbox()
        self.assertAlmostEqual((bx1 + bx2) / 2, self.model.width / 2)
        self.assertAlmostEqual((by1 + by2) / 2, self.model.height / 2)

    def test_duplicate_and_remove(self) -> None:
        elem = TextElement("复制测试", x=10, y=10)
        self.model.add_element(elem)

        dup = self.model.duplicate_selected()
        self.assertIsNotNone(dup)
        self.assertEqual(len(self.model.elements), 2)
        self.assertNotEqual(dup.id, elem.id)

        # Remove duplicate
        self.assertTrue(self.model.remove_selected())
        self.assertEqual(len(self.model.elements), 1)

    def test_center_alignments(self) -> None:
        elem = TextElement("居中测试", x=0, y=0)
        self.model.add_element(elem)

        self.model.center_selected_horizontal()
        self.assertAlmostEqual(elem.x, (224 - elem.w) / 2, delta=0.5)

        self.model.center_selected_vertical()
        self.assertAlmostEqual(elem.y, (96 - elem.h) / 2, delta=0.5)

    def test_templates_all_render_valid_raster(self) -> None:
        templates = ["姓名贴", "食品保质期", "厨房收纳", "收纳整理", "警示提示", "极简文字"]
        for tmpl in templates:
            self.model.apply_template(tmpl)
            raster = self.model.render_native_raster()
            self.assertEqual(raster.size, (96, 224), f"Template {tmpl} failed size check")
            self.assertEqual(raster.mode, "L")

    def test_hollow_shape_hit_test_pass_through(self) -> None:
        border = ShapeElement("border_rect", x=2, y=2, w=220, h=92, line_width=2)
        # Inside the hollow frame should pass through (return False)
        self.assertFalse(border.hit_test(110, 46))
        # On the border perimeter should hit (return True)
        self.assertTrue(border.hit_test(2, 46))
        self.assertTrue(border.hit_test(2, 2))


class BluetoothScanTests(unittest.TestCase):
    def test_scan_printers_returns_structured_results(self) -> None:
        fixture = {"SPBluetoothDataType": [{
            "device_connected": [{"Example Keyboard": {
                "device_address": "00-11-22-33-44-66",
                "device_minorType": "Keyboard",
            }}],
            "device_not_connected": [
                {"Q1A_SS_4455": {
                    "device_address": "00-11-22-33-44-55",
                    "device_minorType": "Imaging Device",
                    "device_rssi": "-55",
                }},
                {"Duplicate printer": {"device_address": "00:11:22:33:44:55"}},
            ],
        }]}
        result = subprocess.CompletedProcess(
            ["system_profiler", "-json", "SPBluetoothDataType"],
            0, stdout=json.dumps(fixture), stderr="",
        )
        with patch("labelprinter.core.subprocess.run", return_value=result) as run:
            devices = scan_printers()
        run.assert_called_once_with(
            ["system_profiler", "-json", "SPBluetoothDataType"],
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(devices, [
            {"address": "00:11:22:33:44:55", "name": "Q1A_SS_4455",
             "connected": False, "minor_type": "Imaging Device", "rssi": "-55", "is_printer": True},
            {"address": "00:11:22:33:44:66", "name": "Example Keyboard",
             "connected": True, "minor_type": "Keyboard", "rssi": "", "is_printer": False},
        ])


if __name__ == "__main__":
    unittest.main()
