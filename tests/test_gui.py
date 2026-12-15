from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

SKIP_TK_TESTS = os.environ.get("DELI_SKIP_TK_TESTS") == "1"
# Opt out before importing tkinter, which may not be installed at all. Without
# this explicit flag, missing Tk/display and all assertion failures stay errors.
if not SKIP_TK_TESTS:
    import tkinter as tk
    from labelprinter.gui import ModernPrinterGUI


@unittest.skipIf(SKIP_TK_TESTS, "DELI_SKIP_TK_TESTS=1: Tk/display tests explicitly disabled")
class ModernPrinterGUITests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = tk.Tk()
        self.addCleanup(self.root.destroy)
        self.root.withdraw()
        theme = patch("labelprinter.gui.is_macos_dark_mode", return_value=False)
        theme.start()
        self.addCleanup(theme.stop)
        scan = patch.object(ModernPrinterGUI, "scan_bluetooth")
        scan.start()
        self.addCleanup(scan.stop)
        self.mock_core = MagicMock()
        self.mock_cli = MagicMock()
        self.gui = ModernPrinterGUI(self.root, cli=self.mock_cli, core=self.mock_core)

    def test_initial_state(self) -> None:
        self.assertIsNotNone(self.gui.model)
        self.assertEqual(self.gui.print_button["text"], "🖨️ 打印标签")
        self.assertTrue(hasattr(self.gui, "test_connection"))

    def test_hand_cursor_survives_button_state_changes(self) -> None:
        expected = "pointinghand" if sys.platform == "darwin" else "hand2"
        button = self.gui.print_button
        self.assertEqual(button["cursor"], expected)
        for tab in self.gui.tab_buttons.values():
            self.assertEqual(tab["cursor"], expected)

        def configure_dict(state):
            button.configure({"state": state})

        def set_item(state):
            button["state"] = state

        for change in (button.set_state, lambda state: button.configure(state=state),
                       lambda state: button.config(state=state), configure_dict, set_item):
            with self.subTest(change=change):
                change("disabled")
                self.assertEqual(button["cursor"], "arrow")
                change("normal")
                self.assertEqual(button["cursor"], expected)

    def test_insert_date_presets(self) -> None:
        self.gui.model.clear()
        self.gui.insert_date("today")
        elem = self.gui.model.elements[0]
        self.assertIn("-", elem.text)

        self.gui.model.clear()
        self.gui.insert_date("chinese")
        elem = self.gui.model.elements[0]
        self.assertIn("年", elem.text)
        self.assertIn("月", elem.text)

        self.gui.model.clear()
        self.gui.insert_date("exp30")
        elem = self.gui.model.elements[0]
        self.assertIn("保质", elem.text)

    def test_connection_resolution(self) -> None:
        self.gui.address.set("Q1A_SS_4455 (00:11:22:33:44:55) [🖨️打印机]")
        target, channel, wait = self.gui._connection()
        self.assertEqual(target, "00:11:22:33:44:55")
        self.assertEqual(channel, 1)

    def test_connection_rejects_empty_address_without_scanned_devices(self) -> None:
        self.gui.scanned_devices = []
        self.gui.address.set("")
        # A local serial-port name must never silently select another printer.
        port = Path("/dev/cu.Q1A_SS_4455")
        with patch("glob.glob", return_value=[str(port)]), patch(
            "labelprinter.gui.Path.glob", return_value=[port],
        ):
            with self.assertRaisesRegex(ValueError, "请先选择或输入打印机"):
                self.gui._connection()
        self.assertEqual(self.gui.address.get(), "")

    def test_poll_events_print_acknowledged(self) -> None:
        self.gui._events.put(("print", (True, {"state": "acknowledged", "acknowledged": True})))
        self.gui._poll_events()
        self.assertIn("打印完成", self.gui.status_text.get())
        self.assertEqual(self.gui.conn_pill["text"], "● 打印完成")

    def test_poll_events_print_not_transmitted(self) -> None:
        with patch("tkinter.messagebox.showerror") as mock_err:
            self.gui._events.put(("print", (True, {
                "state": "not_transmitted",
                "acknowledged": False,
                "transport_exit_code": 1,
                "detail": "device not connected",
            })))
            self.gui._poll_events()
            self.assertIn("未收到响应", self.gui.status_text.get())
            self.assertEqual(self.gui.conn_pill["text"], "● 未收到响应")
            mock_err.assert_called_once()

    def test_poll_events_test_conn_success(self) -> None:
        with patch("tkinter.messagebox.showinfo") as mock_info:
            self.gui._events.put(("test_conn", (True, {
                "connected": True,
                "rfid": "tag",
                "media": {"w": "15", "h": "30", "t": "gaps"},
            })))
            self.gui._poll_events()
            self.assertIn("在线已连接", self.gui.conn_pill["text"])
            self.assertIn("15×30mm", self.gui.media_info.get())
            mock_info.assert_called_once()

    def test_poll_events_test_conn_offline(self) -> None:
        with patch("tkinter.messagebox.showwarning") as mock_warn:
            self.gui._events.put(("test_conn", (True, {
                "connected": False,
                "rfid": "timeout_or_empty",
                "detail": "",
            })))
            self.gui._poll_events()
            self.assertIn("离线/休眠", self.gui.conn_pill["text"])
            mock_warn.assert_called_once()

    def test_reset_print_btn(self) -> None:
        self.gui.print_button.configure(state="disabled", text="测试中")
        self.gui._reset_print_btn()
        self.assertEqual(self.gui.print_button["text"], "🖨️ 打印标签")
        self.assertEqual(self.gui.print_button["state"], "normal")

    def test_toggle_theme(self) -> None:
        initial_theme = self.gui.theme.name
        self.gui.toggle_theme()
        toggled_theme = self.gui.theme.name
        self.assertNotEqual(initial_theme, toggled_theme)
        self.assertIn(toggled_theme, ("light", "dark"))
        self.gui.toggle_theme()
        self.assertEqual(self.gui.theme.name, initial_theme)

    def test_fd01_event_does_not_popup_modal_warning(self) -> None:
        with patch("tkinter.messagebox.showwarning") as mock_warn, patch("tkinter.messagebox.showerror") as mock_err:
            self.gui._events.put(("print", (True, {
                "state": "device_event",
                "events": ["FD01"],
                "device_event_fd01": True,
            })))
            self.gui._poll_events()
            mock_warn.assert_not_called()
            mock_err.assert_not_called()
            self.assertIn("FD 01", self.gui.status_text.get())
            self.assertIn("兼容耗材", self.gui.conn_pill["text"])

    def test_apply_template_selects_text_for_immediate_editing(self) -> None:
        self.gui.apply_template("food_exp")
        self.assertIsNotNone(self.gui.model.selected_element)
        self.assertEqual(self.gui.model.selected_element.type, "text")
        editor_content = self.gui.text_editor.get("1.0", "end-1c")
        self.assertIn("自制点心", editor_content)
        self.assertEqual(self.gui.active_tab, "text")

    def test_custom_paper_spec(self) -> None:
        self.gui.model.set_paper_spec(
            width_px=372,
            height_px=96,
            width_mm=50.0,
            height_mm=15.0,
            paper_name="15 × 50 mm",
            paper_type="continuous",
        )
        self.assertEqual(self.gui.model.width, 372)
        self.assertEqual(self.gui.model.height, 96)
        self.assertEqual(self.gui.model.paper_type, "continuous")
        raster = self.gui.model.render_native_raster()
        self.assertEqual(raster.size, (96, 372))


if __name__ == "__main__":
    unittest.main()
