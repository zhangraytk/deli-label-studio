from __future__ import annotations

import base64
import io
import json
import os
import subprocess
import sys
import unittest
import tempfile
from PIL import Image, ImageOps
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BRIDGE = ROOT / "labelprinter" / "swift_bridge.py"


class SwiftBridgeTests(unittest.TestCase):
    def run_commands(self, *commands: dict) -> list[dict]:
        payload = "\n".join(json.dumps(command, ensure_ascii=False) for command in commands) + "\n"
        result = subprocess.run(
            [sys.executable, str(BRIDGE)], input=payload, text=True, capture_output=True, check=True
        )
        return [json.loads(line) for line in result.stdout.splitlines()]

    def test_print_status_and_invalid_submission_do_not_change_canvas(self) -> None:
        before, idle, invalid, after = self.run_commands(
            {"command": "state"},
            {"command": "printStatus"},
            {"command": "print", "args": {"target": "printer", "count": 100}},
            {"command": "state"},
        )
        self.assertEqual(idle["printStatus"], {
            "phase": "idle", "total": 0, "confirmed": 0, "unconfirmed": 0, "cancelled": 0, "queued": 0, "message": "",
        })
        self.assertIn("error", invalid)
        self.assertEqual(before["state"], after["state"])

    def test_edit_undo_and_atomic_center(self) -> None:
        responses = self.run_commands(
            {"id": 1, "command": "state"},
            {"id": 2, "command": "addText"},
            {"id": 3, "command": "patch", "args": {"text": "桥接测试"}},
            {"id": 4, "command": "undo"},
            {"id": 5, "command": "alignCenter"},
            {"id": 6, "command": "undo"},
        )
        self.assertEqual([item.get("id") for item in responses], list(range(1, 7)))
        self.assertEqual(responses[2]["state"]["elements"][-1]["text"], "桥接测试")
        self.assertEqual(responses[3]["state"]["elements"][-1]["text"], "新文字")
        before = responses[3]["state"]["elements"][-1]
        after = responses[5]["state"]["elements"][-1]
        self.assertEqual((after["x"], after["y"]), (before["x"], before["y"]))

    def test_canvas_copy_cut_and_paste(self) -> None:
        initial, copied, pasted_once, cut, pasted = self.run_commands(
            {"command": "state"}, {"command": "copy"}, {"command": "paste"},
            {"command": "cut"}, {"command": "paste"},
        )
        source = next(item for item in initial["state"]["elements"] if item["id"] == initial["state"]["selectedId"])
        duplicate = next(item for item in pasted_once["state"]["elements"] if item["id"] == pasted_once["state"]["selectedId"])
        self.assertNotEqual(source["id"], duplicate["id"])
        self.assertEqual(duplicate["text"], source["text"])
        self.assertEqual(len(cut["state"]["elements"]), len(initial["state"]["elements"]))
        restored = next(item for item in pasted["state"]["elements"] if item["id"] == pasted["state"]["selectedId"])
        self.assertNotEqual(restored["id"], duplicate["id"])
        self.assertEqual(restored["text"], source["text"])

    def test_center_each_axis_and_both_with_undo(self) -> None:
        start, x, y, moved, both, undone = self.run_commands(
            {"command": "patch", "args": {"x": -18, "y": 106, "rotation": 90}},
            {"command": "alignCenter", "args": {"axis": "x"}},
            {"command": "alignCenter", "args": {"axis": "y"}},
            {"command": "patch", "args": {"x": -18, "y": 106}},
            {"command": "alignCenter"},
            {"command": "undo"},
        )
        def selected(response):
            state = response["state"]
            return next(item for item in state["elements"] if item["id"] == state["selectedId"])
        self.assertEqual(selected(start)["y"], selected(x)["y"])
        self.assertEqual(selected(x)["x"], selected(y)["x"])
        self.assertEqual(selected(y), selected(both))
        self.assertEqual(selected(moved), selected(undone))
        self.assertAlmostEqual(selected(y)["x"] + selected(y)["w"] / 2, y["state"]["width"] / 2)
        self.assertAlmostEqual(selected(y)["y"] + selected(y)["h"] / 2, y["state"]["height"] / 2)

    def test_editor_shows_rotated_overflow_and_thermal_preview_clips_at_paper(self) -> None:
        design = {"elements": [
            {"id": "shape", "type": "shape", "shape_type": "filled_rect",
             "x": -30, "y": 5, "w": 50, "h": 20, "rotation": 90},
        ], "selectedId": "shape"}
        response, moved, undone = self.run_commands(
            {"command": "replace", "args": {"state": design}},
            {"command": "patch", "args": {"x": -180, "w": 300}},
            {"command": "undo"},
        )
        state = response["state"]
        layer = state["editorLayers"]["shape"]
        editor = Image.open(io.BytesIO(base64.b64decode(layer["png"]))).convert("LA")
        left, _, _, _ = editor.getchannel("A").getbbox()
        self.assertLess(layer["x"] + left * layer["width"] / editor.width, 0)
        thermal = Image.open(io.BytesIO(base64.b64decode(state["preview"])))
        self.assertEqual(thermal.size, (560, 240))
        self.assertEqual(thermal.getpixel((0, 30)), 0)
        self.assertEqual(thermal.getpixel((30, 30)), 255)
        self.assertEqual((moved["state"]["elements"][0]["x"], moved["state"]["elements"][0]["w"]), (-180, 300))
        self.assertEqual(undone["state"]["elements"], state["elements"])

    def test_large_text_grows_in_editor_thermal_and_native_rasters(self) -> None:
        design = {"elements": [
            {"id": "text", "type": "text", "text": "大", "x": 4, "y": 4, "font_size": 28},
        ], "selectedId": "text"}
        sizes = (28, 40, 72)
        commands = [{"command": "replace", "args": {"state": design}}]
        for size in sizes:
            commands.extend((
                {"command": "patch", "args": {"font_size": size}},
                {"command": "calibrationPreview"},
            ))
        _, *responses = self.run_commands(*commands)

        def glyph_width(png: str, *, editor: bool = False) -> int:
            with Image.open(io.BytesIO(base64.b64decode(png))) as image:
                ink = image.getchannel("A") if editor else ImageOps.invert(image.convert("L"))
                bounds = ink.getbbox()
                self.assertIsNotNone(bounds)
                return bounds[2] - bounds[0]

        editor, thermal, native = [], [], []
        for state_response, native_response in zip(responses[::2], responses[1::2]):
            state = state_response["state"]
            editor.append(glyph_width(state["editorLayers"]["text"]["png"], editor=True))
            thermal.append(glyph_width(state["preview"]))
            native.append(glyph_width(native_response["calibrationPreview"]))
        for widths in (editor, thermal, native):
            self.assertLess(widths[0], widths[1], widths)
            self.assertLess(widths[1], widths[2], widths)
        for preview, printed in zip(thermal, native):
            self.assertAlmostEqual(preview / 2.5, printed, delta=2)

    def test_contiguous_property_updates_share_one_undo_step(self) -> None:
        responses = self.run_commands(
            {"id": 1, "command": "state"},
            {"id": 2, "command": "patch", "args": {"font_size": 20}},
            {"id": 3, "command": "patch", "args": {"font_size": 24}},
            {"id": 4, "command": "undo"},
        )
        def selected_item(response: dict) -> dict:
            state = response["state"]
            return next(item for item in state["elements"] if item["id"] == state["selectedId"])

        original_size = selected_item(responses[0])["font_size"]
        self.assertEqual(selected_item(responses[2])["font_size"], 24)
        self.assertEqual(selected_item(responses[3])["font_size"], original_size)

    def test_replace_restores_preset_state_and_is_undoable(self) -> None:
        original = self.run_commands({"command": "state"})[0]["state"]
        preset = {key: original[key] for key in ("width", "height", "paperName", "paperType", "widthMM", "heightMM", "elements", "selectedId", "viewRotation")}
        preset["elements"] = []
        preset["selectedId"] = None
        preset["paperName"] = "自定义预设"
        result = self.run_commands({"command": "replace", "args": {"state": preset}})[0]
        self.assertEqual(result["state"]["paperName"], "自定义预设")
        self.assertEqual(result["state"]["elements"], [])
        preset.update(width=320, height=128, widthMM=40, heightMM=20)
        initial, applied, undone, redone = self.run_commands(
            {"command": "state"}, {"command": "replace", "args": {"state": preset}},
            {"command": "undo"}, {"command": "redo"},
        )
        self.assertTrue(result["state"]["canUndo"])
        self.assertEqual((applied["state"]["width"], applied["state"]["height"]), (320, 128))
        self.assertEqual(undone["state"]["elements"], initial["state"]["elements"])
        self.assertEqual(undone["state"]["paperName"], original["paperName"])
        self.assertEqual(redone["state"]["paperName"], "自定义预设")

        responses = self.run_commands(
            {"command": "state"},
            {"command": "addText"},
            {"command": "patch", "args": {"rotation": 90}},
            {"command": "undo"},
            {"command": "addSymbol", "args": {"symbol": "★", "title": "星星"}},
            {"command": "patch", "args": {"rotation": 270}},
            {"command": "addShape", "args": {"kind": "rounded_rect"}},
            {"command": "patch", "args": {"rotation": 90}},
        )
        self.assertEqual(responses[2]["state"]["elements"][-1]["rotation"], 90)
        self.assertEqual(responses[3]["state"]["elements"][-1]["rotation"], 0)
        self.assertEqual(responses[5]["state"]["elements"][-1]["rotation"], 270)
        self.assertEqual(responses[7]["state"]["elements"][-1]["rotation"], 90)

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "wide.png"
            Image.new("RGB", (400, 100), "gray").save(path)
            responses = self.run_commands(
                {"command": "addImage", "args": {"path": str(path)}},
                {"command": "patch", "args": {"w": 120}},
                {"command": "crop", "args": {"rect": [0.25, 0, 0.75, 1]}},
                {"command": "undo"},
                {"command": "patch", "args": {"dither": "bayer"}},
                {"command": "crop", "args": {"rect": [1, 0, 0, 1]}},
            )
            images = [r["state"]["elements"][-1] for r in responses[:5]]
            self.assertAlmostEqual(images[0]["w"] / images[0]["h"], 4)
            self.assertAlmostEqual(images[1]["h"], 30)
            self.assertAlmostEqual(images[2]["w"] / images[2]["h"], 2)
            self.assertEqual(images[3]["crop"], [0, 0, 1, 1])
            self.assertAlmostEqual(images[3]["w"] / images[3]["h"], 4)
            self.assertEqual(images[4]["dither"], "bayer")
            self.assertIn("error", responses[5])

    def test_rotation_undo_and_view_independence(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "wide.png"
            Image.new("RGB", (400, 100), "gray").save(path)
            responses = self.run_commands(
                {"command": "addImage", "args": {"path": str(path)}},
                {"command": "patch", "args": {"rotation": 90}},
                {"command": "patch", "args": {"rotation": 180}},
                {"command": "undo"},
                {"command": "undo"},
                {"command": "redo"},
                {"command": "rotateCanvas", "args": {"degrees": -90}},
                {"command": "rotateCanvas", "args": {"degrees": 90}},
            )
            states = [r["state"] for r in responses]
            items = [s["elements"][-1] for s in states]
            self.assertEqual([i["rotation"] for i in items[:6]], [0, 90, 180, 90, 0, 90])
            self.assertAlmostEqual(items[1]["w"] / items[1]["h"], 0.25)
            self.assertGreater(items[1]["y"] + items[1]["h"], states[1]["height"])
            self.assertAlmostEqual(items[1]["y"] + items[1]["h"] / 2, items[0]["y"] + items[0]["h"] / 2)
            self.assertEqual(items[4], items[0])
            self.assertEqual(states[5]["preview"], states[6]["preview"])
            self.assertEqual(states[6]["viewRotation"], 270)
            self.assertEqual(states[7]["viewRotation"], 0)

    @unittest.skipUnless(sys.platform == "darwin", "Swift preset encoding requires macOS")
    @unittest.skipIf(os.environ.get("DELI_SKIP_SWIFT_TESTS") == "1", "Swift validation runs in macOS Actions")
    def test_swift_preset_roundtrip_preserves_design_and_render(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            source_image = Path(folder) / "source.png"
            Image.new("RGB", (80, 40), "black").save(source_image)
            state = self.run_commands(
                {"command": "template", "args": {"name": "食品保质期"}},
                {"command": "addShape", "args": {"kind": "divider_h"}},
                {"command": "patch", "args": {"rotation": 90}},
                {"command": "addImage", "args": {"path": str(source_image)}},
                {"command": "crop", "args": {"rect": [0.25, 0, 1, 1]}},
                {"command": "patch", "args": {"rotation": 90, "dither": "bayer"}},
                {"command": "addCounter"},
                {"command": "patch", "args": {"counter": {
                    "mode": "letters", "start": "AB", "step": 2, "descending": True,
                }}},
                {"command": "rotateCanvas", "args": {"degrees": 270}},
            )[-1]["state"]
            state_path = Path(folder) / "state.json"
            state_path.write_text(json.dumps(state))
            swift = (ROOT / "macapp/Sources/DeliLabelStudio/main.swift").read_text()
            declarations = swift[swift.index("struct ElementInfo:"):swift.index("actor PythonBridge")]
            script = Path(folder) / "roundtrip.swift"
            script.write_text("import Foundation\nimport AppKit\n" + declarations + '''
let state = try JSONDecoder().decode(LabelState.self, from: Data(contentsOf: URL(fileURLWithPath: CommandLine.arguments[1])))
let data = try JSONEncoder().encode(LabelPreset(state))
FileHandle.standardOutput.write(data)
''')
            result = subprocess.run(["swift", str(script), str(state_path)], capture_output=True, check=True)
            preset = json.loads(result.stdout)
            self.assertNotIn("preview", preset)
            for before, after in zip(state["elements"], preset["elements"]):
                for key, value in before.items():
                    if value is not None:
                        self.assertEqual(after.get(key), value, key)
            restored = self.run_commands({"command": "replace", "args": {"state": preset}})[0]["state"]
            self.assertEqual(restored["elements"], state["elements"])
            self.assertEqual(restored["preview"], state["preview"])
            self.assertEqual(restored["viewRotation"], 270)

    def test_delayed_patch_targets_original_element(self) -> None:
        initial = self.run_commands({"command": "state"})[0]["state"]
        original_id = initial["selectedId"]
        responses = self.run_commands(
            {"command": "replace", "args": {"state": initial}},
            {"command": "addText"},
            {"command": "patch", "args": {"elementId": original_id, "text": "定向编辑"}})
        state = responses[-1]["state"]
        self.assertEqual(next(e for e in state["elements"] if e["id"] == original_id)["text"], "定向编辑")
        self.assertEqual(state["elements"][-1]["text"], "新文字")
        self.assertNotEqual(state["selectedId"], original_id)

    def test_defaults_are_complete_and_do_not_change_active_design(self) -> None:
        before, defaults, after = self.run_commands(
            {"command": "state"}, {"command": "defaults"}, {"command": "state"})
        self.assertEqual(before["state"], after["state"])
        self.assertEqual(len(defaults["templates"]), 6)
        for template in defaults["templates"]:
            for key in ("preview", "designPreview", "canUndo", "canRedo", "viewRotation"):
                self.assertIn(key, template["state"])

    def test_invalid_replace_preserves_current_state(self) -> None:
        before, invalid, after = self.run_commands(
            {"command": "state"},
            {"command": "replace", "args": {"state": {"width": 300, "elements": [{"type": "text", "rotation": 45}]}}},
            {"command": "state"})
        self.assertIn("error", invalid)
        self.assertEqual(before["state"], after["state"])

    @unittest.skipIf(os.environ.get("DELI_SKIP_SWIFT_TESTS") == "1", "Swift validation runs in macOS Actions")
    def test_swift_preset_store_restore_and_managed_assets(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            image = Path(folder) / "source.png"
            Image.new("RGB", (80, 40), "black").save(image)
            state = self.run_commands({"command": "addImage", "args": {"path": str(image)}})[0]["state"]
            state_path = Path(folder) / "state.json"
            state_path.write_text(json.dumps(state))
            source = (ROOT / "macapp/Sources/DeliLabelStudio/main.swift").read_text()
            declarations = source[source.index("struct ElementInfo:"):source.index("actor PythonBridge")]
            store = (ROOT / "macapp/Sources/DeliLabelStudio/PresetStore.swift").read_text()
            script = Path(folder) / "store.swift"
            script.write_text("import AppKit\n" + declarations + store + '''
let url = URL(fileURLWithPath: CommandLine.arguments[1])
let state = try JSONDecoder().decode(LabelState.self, from: Data(contentsOf: url))
let directory = url.deletingLastPathComponent().appendingPathComponent("Presets")
let original = PresetEntry(id: "default:test", name: "默认", design: LabelPreset(state), thumbnail: state.preview, defaultID: "test")
let store = PresetStore(directory: directory)
try store.load(defaults: [original])
try store.rename(original.id, name: "修改后")
try store.restoreDefault(original.id)
precondition(store.library.entries[0].name == "默认")
let custom = try store.save(name: "自定义", state: state)
let saved = store.library.entries.first { $0.id == custom }!
let managedPath = saved.design.elements.last!.image_path!
precondition(managedPath.contains("/Assets/"))
try FileManager.default.removeItem(atPath: state.elements.last!.image_path!)
precondition(FileManager.default.fileExists(atPath: managedPath))
try store.delete(original.id)
precondition(!store.library.entries.contains { $0.id == original.id })
try store.undoDelete()
precondition(store.library.entries.contains { $0.id == original.id })
try store.delete(original.id)
try store.restoreAllDefaults()
precondition(store.library.entries.contains { $0.id == original.id })
precondition(store.library.entries.contains { $0.id == custom })
let reload = PresetStore(directory: directory)
try reload.load(defaults: [original])
precondition(reload.library.entries.count == 2)
print("preset lifecycle OK")
''')
            result = subprocess.run(["swift", str(script), str(state_path)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("preset lifecycle OK", result.stdout)

    def test_invalid_json_does_not_reuse_previous_request_id(self) -> None:
        result = subprocess.run(
            [sys.executable, str(BRIDGE)], input='{"id":1,"command":"state"}\n{bad json\n',
            text=True, capture_output=True, check=True,
        )
        responses = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual(responses[0]["id"], 1)
        self.assertIsNone(responses[1]["id"])
        self.assertIn("error", responses[1])


if __name__ == "__main__":
    unittest.main()
