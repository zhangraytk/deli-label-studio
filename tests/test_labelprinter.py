import base64
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from labelprinter import core
from labelprinter import mcp_server


class CoreTests(unittest.TestCase):
    def test_render_text_is_exact_label_size(self):
        png = core.render_text("你好\nA1", 18)
        image = Image.open(io.BytesIO(png))
        self.assertEqual(image.size, (96, 224))
        self.assertEqual(image.mode, "L")
        self.assertLess(len(set(image.getdata())), 256)

    def test_render_text_requires_content(self):
        with self.assertRaises(ValueError):
            core.render_text(" \n")

    def test_render_image_fits_and_thresholds(self):
        source = Image.new("RGB", (500, 100), "black")
        with tempfile.TemporaryDirectory(prefix="deli-label-test-") as folder:
            path = Path(folder) / "image.png"
            source.save(path)
            png = core.render_image(path)
        result = Image.open(io.BytesIO(png))
        self.assertEqual(result.size, (96, 224))
        self.assertEqual(set(result.getdata()), {0, 255})

    def test_print_requires_explicit_confirmation(self):
        with self.assertRaisesRegex(ValueError, "confirmed=true"):
            core.print_png(core.render_text("test"), "printer")

    def test_print_reports_fd01_as_event_not_physical_result(self):
        fake = mock.Mock(returncode=8, stdout="EXPECTED_ACK_RECEIVED\nRX 2: FD 01\n", stderr="PRINT_CANCELLED")
        with mock.patch("labelprinter.core.subprocess.run", return_value=fake):
            outcome = core.print_png(core.render_text("test"), "printer", confirmed=True)
        self.assertTrue(outcome["initialized"])
        self.assertTrue(outcome["device_event_fd01"])
        self.assertFalse(outcome["final_ack"])
        self.assertEqual(outcome["physical_result"], "unknown")


class MCPTests(unittest.TestCase):
    def test_initialize_and_tools_list(self):
        init = mcp_server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        self.assertEqual(init["result"]["serverInfo"]["name"], "deli-label-printer")
        tools = mcp_server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        names = {tool["name"] for tool in tools["result"]["tools"]}
        self.assertIn("text", names)
        self.assertIn("image", names)
        self.assertIn("print", names)

    def test_mcp_preview_returns_png_image(self):
        result = mcp_server.call_tool("preview_text", {"text": "测试"})
        self.assertEqual(result["content"][0]["mimeType"], "image/png")
        data = base64.b64decode(result["content"][0]["data"])
        self.assertTrue(data.startswith(b"\x89PNG"))

    def test_print_tool_error_without_confirmation(self):
        response = mcp_server.handle({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "print_text", "arguments": {"target": "printer", "text": "hello", "confirmed": False}}})
        self.assertEqual(response["result"]["content"][0]["text"], "{\"state\": \"dry_run\", \"transmitted\": false, \"acknowledged\": false, \"message\": \"Set send=true only after user confirmation.\"}")


if __name__ == "__main__":
    unittest.main()
