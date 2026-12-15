from __future__ import annotations

import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from labelprinter import core
from labelprinter import mcp_server


class CoreRenderTests(unittest.TestCase):
    def test_text_rotates_landscape_layout_to_native_dimensions(self):
        png = core.render_text("中文\n标签", font_size=18)
        image = Image.open(io.BytesIO(png))
        self.assertEqual(image.size, (96, 224))
        self.assertEqual(image.mode, "L")
        self.assertLess(min(image.getdata()), 255)

    def test_render_image_fits_and_thresholds(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source.png"
            Image.new("RGB", (224, 48), (100, 100, 100)).save(source)
            png = core.render_image(source, threshold=128)
        image = Image.open(io.BytesIO(png))
        self.assertEqual(image.size, (96, 224))
        self.assertEqual(image.getpixel((48, 112)), 0)
        self.assertEqual(set(image.getdata()), {0, 255})

    def test_output_path_returns_path_and_writes_png(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "nested" / "label.png"
            result = core.render_text("OK", output=target)
            self.assertEqual(result, target)
            self.assertEqual(Image.open(target).size, (96, 224))

    def test_preview_dispatch_and_validation(self):
        self.assertEqual(Image.open(io.BytesIO(core.preview({"type": "text", "text": "OK"}))).size, (96, 224))
        with self.assertRaises(ValueError):
            core.preview({"type": "other"})

    def test_render_image_threshold_range_is_validated(self):
        with self.assertRaises(ValueError):
            core.render_image("unused.png", threshold=256)


class PrintAndMcpTests(unittest.TestCase):
    @patch("labelprinter.core.subprocess.run")
    def test_dry_run_does_not_take_lock_or_add_send_flag(self, run):
        run.return_value = type("Result", (), {"returncode": 0, "stdout": "DRY-RUN", "stderr": ""})()
        result = core.print_image("label.png", name="Q1A", send=False)
        self.assertEqual(result["state"], "dry_run")
        self.assertFalse(result["transmitted"])
        run.assert_not_called()

    @patch("labelprinter.core.subprocess.run")
    def test_ack_and_fd01_are_reported_separately(self, run):
        run.return_value = type("Result", (), {
            "returncode": 7,
            "stdout": "CHANNEL_OPENED\nEXPECTED_ACK_RECEIVED\n",
            "stderr": "PRINT_CANCELLED: received FD 01 (vendor app cancellation event)\n",
        })()
        result = core.print_image("label.png", name="Q1A", send=True)
        self.assertEqual(result["state"], "not_transmitted")
        self.assertFalse(result["transmitted"])
        self.assertFalse(result["acknowledged"])
        self.assertEqual(result["events"], ["FD01"])

    @patch("labelprinter.core.subprocess.run")
    def test_final_ack_confirms_transmission(self, run):
        run.return_value = type("Result", (), {
            "returncode": 0,
            "stdout": "CHANNEL_OPENED\nEXPECTED_ACK_RECEIVED\nFINAL_ACK_RECEIVED\n",
            "stderr": "",
        })()
        result = core.print_image("label.png", name="Q1A", send=True)
        self.assertEqual(result["state"], "acknowledged")
        self.assertTrue(result["transmitted"])
        self.assertTrue(result["acknowledged"])

    @patch("labelprinter.core.subprocess.run")
    def test_only_image_stage_fd01_can_mark_a_fully_sent_image(self, run):
        for marker, expected in [
            ("PRINT_EVENT_FD01_INIT", False),
            ("PRINT_EVENT_FD01_IMAGE", True),
        ]:
            with self.subTest(marker=marker):
                run.return_value = type("Result", (), {
                    "returncode": 8,
                    "stdout": f"EXPECTED_ACK_RECEIVED\nIMAGE_PAYLOAD_SENT\n{marker}\n",
                    "stderr": "",
                })()
                result = core.print_image("label.png", name="Q1A", send=True)
                self.assertEqual(result["image_sent_with_fd01"], expected)
                self.assertEqual(result["events"], ["FD01"])
                self.assertFalse(result["acknowledged"])

    def test_stdio_mcp_initialize_and_tool_listing(self):
        initialized = mcp_server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        self.assertEqual(initialized["result"]["protocolVersion"], "2024-11-05")
        listed = mcp_server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        names = {tool["name"] for tool in listed["result"]["tools"]}
        self.assertEqual(names, {"scan", "status", "preview", "text", "image", "print"})
        print_tool = next(tool for tool in listed["result"]["tools"] if tool["name"] == "print")
        self.assertFalse(print_tool["inputSchema"]["properties"]["send"]["default"])

    def test_mcp_image_result_is_embedded_png(self):
        result = mcp_server.call_tool("text", {"text": "测试"})
        self.assertEqual(result["content"][0]["type"], "image")
        self.assertEqual(result["content"][0]["mimeType"], "image/png")
        import base64
        png = base64.b64decode(result["content"][0]["data"])
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))


if __name__ == "__main__":
    unittest.main()
