from __future__ import annotations

import base64
import io
import json
import math
import sys
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from labelprinter.canvas_model import (  # noqa: E402
    CANVAS_HEIGHT,
    CANVAS_WIDTH,
    CanvasModel,
    CounterElement,
    Element,
    ImageElement,
    ShapeElement,
    StickerElement,
    TextElement,
    text_font_choices,
)
from labelprinter import core  # noqa: E402
from labelprinter.counter_sequence import CounterSequence  # noqa: E402
from labelprinter.print_queue import PrintQueue  # noqa: E402
from labelprinter.printer_controller import PrinterController  # noqa: E402

STICKERS = Path(__file__).resolve().parent / "assets" / "stickers"
model = CanvasModel()
model.apply_template("姓名贴", STICKERS)
_last_patch_at = 0.0
_last_patch_identity: tuple[str | None, tuple[str, ...]] | None = None
view_rotation = 0
_element_clipboard: dict[str, Any] | None = None
print_queue = PrintQueue()
printer_controller = PrinterController()
_print_epoch = 0


def printer_target(args: dict[str, Any]) -> str:
    target = args.get("target", "")
    if not isinstance(target, str) or not target.strip():
        raise ValueError("请先选择打印机")
    return target.strip()


def batch_counters(args: dict[str, Any], count: int) -> dict[str, CounterSequence]:
    counters = {element.id: element.counter for element in model.elements if isinstance(element, CounterElement)}
    overrides = args.get("counters", {})
    if not isinstance(overrides, dict) or overrides.keys() - counters.keys():
        raise ValueError("批量设置中的计数器已变更，请重新打开批量打印")
    for element_id, value in overrides.items():
        counters[element_id] = CounterSequence.from_dict(value)
    for sequence in counters.values():
        sequence.value_at(count - 1)
    return counters


def print_offset(args: dict[str, Any]) -> tuple[int, int]:
    x, y = args.get("offsetX", 0), args.get("offsetY", 0)
    if any(type(value) is not int or abs(value) > 30 for value in (x, y)):
        raise ValueError("打印位置校正须为 −30 到 +30 点的整数")
    return x, y


def native_png(source: CanvasModel, offset: tuple[int, int] = (0, 0), *, landscape: bool = False) -> bytes:
    raster = source.render_native_raster(offset=offset)
    if landscape:
        raster = raster.rotate(-90, expand=True)
    with io.BytesIO() as buffer:
        raster.save(buffer, format="PNG")
        return buffer.getvalue()


def snapshot(source: CanvasModel | None = None, rotation: int | None = None) -> dict[str, Any]:
    model = source if source is not None else globals()["model"]
    design = model.render_pil(scale=2.5, thermal_preview=False)
    thermal = model.render_pil(scale=2.5, thermal_preview=True)
    def encode(image: Any) -> str:
        stream = io.BytesIO()
        image.save(stream, format="PNG")
        return base64.b64encode(stream.getvalue()).decode("ascii")
    boxes = {element.id: list(element.bbox()) for element in model.elements}
    layers = {}
    if source is None:
        for element in model.elements:
            scale = min(2.5, 2048 / max(element.w, element.h))
            layer, (x, y) = model.render_element_layer(element, scale)
            layers[element.id] = {
                "png": encode(layer), "x": x / scale, "y": y / scale,
                "width": layer.width / scale, "height": layer.height / scale,
            }
    return {
        "width": model.width, "height": model.height,
        "paperName": model.paper_name, "paperType": model.paper_type,
        "widthMM": model.width_mm, "heightMM": model.height_mm,
        "viewRotation": view_rotation if rotation is None else rotation,
        "elements": [dict(element.to_dict(), dither=("floyd" if element.dither is True else "none" if element.dither is False else element.dither)) if isinstance(element, ImageElement) else element.to_dict() for element in model.elements],
        "selectedId": model.selected_id,
        "preview": encode(thermal), "designPreview": encode(design), "visualBBoxes": boxes,
        "editorLayers": layers,
        "textFonts": text_font_choices(),
        "canUndo": bool(model._undo_stack), "canRedo": bool(model._redo_stack),
    }


def apply(command: dict[str, Any]) -> dict[str, Any]:
    global _last_patch_at, _last_patch_identity, view_rotation, _element_clipboard, _print_epoch
    name = command.get("command", "state")
    if name not in ("patch", "batchPreview", "calibrationPreview", "printStatus"):
        _last_patch_identity = None
    args = command.get("args") or {}
    message = ""
    if name == "select":
        model.selected_id = args.get("id")
    elif name == "copy":
        selected = model.get_selected()
        _element_clipboard = selected.to_dict() if selected else None
    elif name == "cut":
        selected = model.get_selected()
        _element_clipboard = selected.to_dict() if selected else None
        if selected:
            model.remove_selected()
    elif name == "paste":
        if _element_clipboard:
            data = dict(_element_clipboard)
            data.update(id=None, x=float(data.get("x", 10)) + 10, y=float(data.get("y", 10)) + 10)
            model.add_element(Element.from_dict(data))
    elif name == "patch":
        target_id = args.get("elementId")
        element = next((item for item in model.elements if item.id == target_id), None) if target_id is not None else model.get_selected()
        if element:
            props = {k: v for k, v in args.items() if k != "elementId"}
            before = element.to_dict()
            candidate = Element.from_dict(before)
            allowed_common = {"x", "y", "w", "h", "rotation"}
            allowed_text = {"text", "font_size", "font_family", "bold", "underline", "align", "vertical", "invert"}
            allowed_visual = {"threshold", "invert", "dither", "lock_aspect"}
            for key, value in props.items():
                if key in allowed_common:
                    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                        raise ValueError(f"无效元素属性: {key}")
                    if key in {"w", "h"} and value <= 0:
                        raise ValueError(f"无效元素尺寸: {key}")
                    if key == "rotation":
                        if value % 90:
                            raise ValueError("旋转角度必须为 90 度整数倍")
                        candidate.rotation = int(value) % 360
                    else:
                        setattr(candidate, key, float(value))
                elif isinstance(candidate, CounterElement) and key == "counter":
                    candidate.counter = CounterSequence.from_dict(value)
                elif isinstance(candidate, TextElement) and key in allowed_text:
                    setattr(candidate, key, value)
                elif isinstance(candidate, (StickerElement, ImageElement)) and key in allowed_visual:
                    if key == "threshold" and (isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 255):
                        raise ValueError("threshold 必须是 0 到 255 的整数")
                    if key == "dither" and value not in (True, False, "none", "floyd", "bayer"):
                        raise ValueError("未知抖动算法")
                    setattr(candidate, key, value)
            if isinstance(candidate, ImageElement):
                if "rotation" in props and (candidate.rotation - int(before.get("rotation", 0))) % 180:
                    # Rotation is about the element center; the rendered image's
                    # aspect ratio changes with quarter turns.
                    center_x, center_y = candidate.x + candidate.w / 2, candidate.y + candidate.h / 2
                    candidate.w, candidate.h = candidate.h, candidate.w
                    if "x" not in props:
                        candidate.x = center_x - candidate.w / 2
                    if "y" not in props:
                        candidate.y = center_y - candidate.h / 2
                if candidate.lock_aspect:
                    ratio = candidate.crop_ratio()
                    if ratio <= 0 or not math.isfinite(ratio):
                        raise ValueError("图片比例无效")
                    if "w" in props and "h" not in props:
                        candidate.h = candidate.w / ratio
                    elif "h" in props and "w" not in props:
                        candidate.w = candidate.h * ratio
            if isinstance(candidate, TextElement):
                if not isinstance(candidate.text, str) or isinstance(candidate.font_size, bool) or not isinstance(candidate.font_size, int) or not 6 <= candidate.font_size <= 72:
                    raise ValueError("文字内容或字号无效")
                if candidate.align not in {"left", "center", "right"}:
                    raise ValueError("文字对齐方式无效")
                if any(not isinstance(getattr(candidate, key), bool) for key in ("bold", "underline", "vertical", "invert")):
                    raise ValueError("文字样式字段必须为布尔值")
                if isinstance(candidate, CounterElement):
                    candidate.set_copy_index(0)
                else:
                    candidate._update_size()
            if not (0 < candidate.w <= 4096 and 0 < candidate.h <= 4096):
                raise ValueError("元素宽高须在 4096 px 以内")
            keys = tuple(sorted(props))
            identity = (element.id, keys)
            now = time.monotonic()
            if "rotation" in props or identity != _last_patch_identity or now - _last_patch_at > 0.65:
                model.save_state()
            _last_patch_identity, _last_patch_at = identity, now
            element.__dict__.update(candidate.__dict__)
    elif name == "replace":
        raw = args.get("state")
        undoable_replace = bool(args.get("undoable", True))
        if not isinstance(raw, dict) or not isinstance(raw.get("elements"), list):
            raise ValueError("预设文件格式无效")
        def finite_number(value: Any, key: str, positive: bool = False) -> float:
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError(f"无效状态字段: {key}")
            if positive and value <= 0:
                raise ValueError(f"无效状态字段: {key}")
            return float(value)
        width = finite_number(raw.get("width", CANVAS_WIDTH), "width", True)
        height = finite_number(raw.get("height", CANVAS_HEIGHT), "height", True)
        if width > 4096 or height > 4096:
            raise ValueError("画布尺寸超出范围")
        width_mm = finite_number(raw.get("widthMM", 30), "widthMM", True)
        height_mm = finite_number(raw.get("heightMM", 15), "heightMM", True)
        paper_name, paper_type = raw.get("paperName", "15 × 30 mm"), raw.get("paperType", "gap")
        if not isinstance(paper_name, str) or not isinstance(paper_type, str):
            raise ValueError("纸张字段类型无效")
        restored = CanvasModel(width=int(width), height=int(height), paper_name=paper_name, paper_type=paper_type, width_mm=width_mm, height_mm=height_mm)
        restored.elements = []
        for data in raw["elements"]:
            if not isinstance(data, dict):
                raise ValueError("元素格式无效")
            if data.get("type", "text") not in {"text", "counter", "sticker", "shape", "image"}:
                raise ValueError("未知元素类型")
            if "id" in data and (not isinstance(data["id"], str) or not data["id"]):
                raise ValueError("元素 ID 无效")
            for key in ("x", "y", "w", "h"):
                if key in data:
                    finite_number(data[key], key, key in {"w", "h"})
            if "rotation" in data:
                rotation = finite_number(data["rotation"], "rotation")
                if rotation % 90:
                    raise ValueError("旋转角度必须为 90 度整数倍")
            if data.get("type", "text") in ("text", "counter"):
                if not isinstance(data.get("text", "标签文字"), str):
                    raise ValueError("文字内容类型无效")
                size = data.get("font_size", 20)
                if isinstance(size, bool) or not isinstance(size, int) or not 6 <= size <= 72:
                    raise ValueError("字号必须为 6 到 72 的整数")
                if data.get("align", "left") not in {"left", "center", "right"}:
                    raise ValueError("文字对齐方式无效")
                for field in ("bold", "italic", "underline", "vertical", "invert"):
                    if field in data and not isinstance(data[field], bool):
                        raise ValueError(f"{field} 必须为布尔值")
            if data.get("type") == "image" and "crop" in data:
                crop = data["crop"]
                if not isinstance(crop, (list, tuple)) or len(crop) != 4 or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in crop) or not (0 <= crop[0] < crop[2] <= 1 and 0 <= crop[1] < crop[3] <= 1):
                    raise ValueError("图片裁切区域无效")
            if data.get("type") == "image":
                if data.get("dither", False) not in (True, False, "none", "floyd", "bayer"):
                    raise ValueError("未知抖动算法")
                threshold = data.get("threshold", 160)
                if isinstance(threshold, bool) or not isinstance(threshold, int) or not 0 <= threshold <= 255:
                    raise ValueError("图片阈值无效")
                path = data.get("image_path")
                if not isinstance(path, str) or not Path(path).is_file():
                    raise ValueError("预设图片文件缺失")
                from PIL import Image
                with Image.open(path) as image:
                    image.verify()
            element = Element.from_dict(data)
            if any(existing.id == element.id for existing in restored.elements):
                raise ValueError("预设包含重复元素 ID")
            if not (0 < element.w <= 4096 and 0 < element.h <= 4096):
                raise ValueError("元素宽高须在 4096 px 以内")
            restored.elements.append(element)
        selected = raw.get("selectedId")
        if selected is not None and (not isinstance(selected, str) or not any(e.id == selected for e in restored.elements)):
            raise ValueError("selectedId 未对应任何元素")
        restored.selected_id = selected
        restored_view = raw.get("viewRotation", 0)
        if isinstance(restored_view, bool) or not isinstance(restored_view, (int, float)) or not math.isfinite(restored_view) or restored_view % 90:
            raise ValueError("画布旋转角度无效")
        # Render the candidate before committing so malformed designs leave the
        # active document and both history stacks intact.
        restored.render_pil(scale=2.5, thermal_preview=False)
        restored.render_pil(scale=2.5, thermal_preview=True)
        if undoable_replace:
            model.save_state()
        else:
            model._undo_stack.clear()
        model.width, model.height = restored.width, restored.height
        model.paper_name, model.paper_type = restored.paper_name, restored.paper_type
        model.width_mm, model.height_mm = restored.width_mm, restored.height_mm
        model.elements, model.selected_id = restored.elements, restored.selected_id
        model._redo_stack.clear()
        view_rotation = int(restored_view) % 360
        model.notify_changed()
    elif name == "defaults":
        templates = []
        for key, label in CanvasModel.default_templates():
            template_model = CanvasModel()
            template_model.apply_template(label, STICKERS)
            state = snapshot(template_model, rotation=0)
            templates.append({"key": key, "name": label, "state": state})
        return {"message": "", "templates": templates, "state": snapshot()}
    elif name == "rotateCanvas":
        view_rotation = (view_rotation + int(args.get("degrees", 90))) % 360
        return {"message": "", "state": snapshot()}
    elif name == "crop":
        element = model.get_selected()
        if not isinstance(element, ImageElement):
            raise ValueError("请选择图片")
        crop = [float(v) for v in args.get("rect", [0, 0, 1, 1])]
        if len(crop) != 4 or not (0 <= crop[0] < crop[2] <= 1 and 0 <= crop[1] < crop[3] <= 1):
            raise ValueError("裁切区域必须在原图内且宽高大于零")
        candidate = ImageElement.from_dict(element.to_dict())
        candidate.crop = crop
        ratio = candidate.crop_ratio()
        width = min(element.w, 4096 * ratio)
        height = width / ratio
        model.save_state()
        element.crop = crop
        element.w, element.h = width, height
    elif name == "addText":
        model.add_element(TextElement("新文字", x=20, y=30))
    elif name == "addCounter":
        model.add_element(CounterElement(x=20, y=30))
    elif name == "addSymbol":
        symbol, title = args.get("symbol", "★"), args.get("title", "符号")
        model.add_element(StickerElement(name=title, symbol=symbol, x=12, y=18, size=44))
    elif name == "addImage":
        path = str(args.get("path", ""))
        if not Path(path).is_file():
            raise ValueError("找不到图片文件")
        element = ImageElement(path, x=10, y=10)
        source_w, source_h = element.source_size()
        if source_w <= 0 or source_h <= 0:
            raise ValueError("图片读取失败，请选择有效的图片文件")
        factor = min((model.width - 20) / source_w, (model.height - 20) / source_h)
        element.w, element.h = source_w * factor, source_h * factor
        model.add_element(element)
    elif name == "addShape":
        kind = args.get("kind", "rounded_rect")
        if kind == "divider_h":
            element = ShapeElement(kind, x=8, y=model.height / 2, w=model.width - 16, h=2)
        elif kind == "divider_v":
            element = ShapeElement(kind, x=model.width / 2, y=6, w=2, h=model.height - 12)
        else:
            element = ShapeElement(kind, x=3, y=3, w=model.width - 6, h=model.height - 6)
        model.add_element(element)
    elif name == "template":
        model.apply_template(args.get("name", "姓名贴"), STICKERS)
    elif name == "duplicate":
        model.duplicate_selected(allow_overflow=True)
    elif name == "delete":
        model.remove_selected()
    elif name == "undo":
        model.undo()
    elif name == "redo":
        model.redo()
    elif name == "alignCenter":
        axis = args.get("axis", "both")
        if axis not in ("x", "y", "both"):
            raise ValueError("未知居中方向")
        model.center_selected(horizontal=axis != "y", vertical=axis != "x")
    elif name == "date":
        kind = args.get("kind", "today")
        today = date.today()
        if kind == "expiry":
            text = f"生产日期 {today:%Y-%m-%d}\n保质期至 {(today + timedelta(days=7)):%Y-%m-%d}"
        elif kind == "chinese":
            text = f"{today.year}年{today.month}月{today.day}日"
        else:
            text = today.strftime("%Y-%m-%d")
        selected = model.get_selected()
        if isinstance(selected, TextElement) and not isinstance(selected, CounterElement):
            model.save_state()
            selected.text = text if not selected.text or selected.text == "新文字" else f"{selected.text}\n{text}"
            selected._update_size()
        else:
            model.add_element(TextElement(text, x=12, y=32, font_size=16))
    elif name == "paper":
        width_mm, height_mm = float(args["widthMM"]), float(args["heightMM"])
        width_px = max(64, round(width_mm * 7.467))
        height_px = max(32, round(height_mm * 6.4))
        model.set_paper_spec(
            paper_name=f"{height_mm:g} × {width_mm:g} mm", width_px=width_px, height_px=height_px,
            width_mm=width_mm, height_mm=height_mm, paper_type=args.get("paperType", "gap")
        )
    elif name == "scan":
        return {"devices": core.scan_printers(), "state": snapshot()}
    elif name == "deviceStatus":
        return {"deviceStatus": printer_controller.status()}
    elif name in ("checkPrinter", "feedPaper"):
        target = printer_target(args)
        if print_queue.status()["phase"] in PrintQueue.ACTIVE_PHASES:
            raise ValueError("打印队列运行中，请待队列结束后操作设备")
        if name == "feedPaper":
            dots = args.get("dots", 8)
            from analysis.printer_controls import feed_job
            feed_job(dots)
            return {"deviceStatus": printer_controller.start(target, "feed", lambda: core.feed_paper(target, dots, send=True))}
        return {"deviceStatus": printer_controller.start(target, "status", lambda: core.printer_status(target))}
    elif name == "calibrationPreview":
        png = native_png(model, print_offset(args), landscape=True)
        return {"calibrationPreview": base64.b64encode(png).decode("ascii")}
    elif name in ("batchPreview", "print"):
        count = args.get("count", 1)
        if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 99:
            raise ValueError("打印份数必须是 1 到 99 的整数")
        counters = batch_counters(args, count)
        if name == "batchPreview":
            return {"counters": [
                {"id": element_id, "examples": [sequence.value_at(index) for index in range(min(count, 7))],
                 "last": sequence.value_at(count - 1)}
                for element_id, sequence in counters.items()
            ]}
        if printer_controller.status()["phase"] == "working":
            raise ValueError("打印机正忙，请等待设备操作完成后打印")
        if "epoch" in args and (type(args["epoch"]) is not int or args["epoch"] != _print_epoch):
            raise ValueError("此打印请求已取消，请重新提交")
        target = printer_target(args)
        if (model.height, model.width) != (core.WIDTH, core.HEIGHT):
            raise ValueError("此打印机当前支持 15 × 30 mm 标签")
        offset = print_offset(args)
        density = args.get("density", 1)
        from analysis.q1a_ss_capture import density_command
        density_command(density)
        if counters:
            # The worker owns this snapshot. Editing the live document cannot change a queued copy.
            document = CanvasModel()
            document._restore_state(model._capture_state())
            elements = [element for element in document.elements if isinstance(element, CounterElement)]
            for element in elements:
                element.counter = counters[element.id]

            def render_copy(index: int) -> bytes:
                for element in elements:
                    element.set_copy_index(index)
                return native_png(document, offset)

            print_queue.enqueue(target, count, render_copy, density=density)
        else:
            print_queue.enqueue(target, count, native_png(model, offset), density=density)
        return {}
    elif name == "printStatus":
        return {"printStatus": print_queue.status()}
    elif name == "cancelPrint":
        epoch = args.get("epoch", _print_epoch + 1)
        if type(epoch) is not int or epoch < _print_epoch:
            raise ValueError("取消请求已过期")
        _print_epoch = epoch
        print_queue.cancel()
        return {"printStatus": print_queue.status()}
    elif name == "export":
        output = Path(str(args.get("path", "")))
        if not str(output):
            raise ValueError("缺少导出路径")
        model.render_native_raster().save(output)
        return {"exported": str(output), "state": snapshot()}
    elif name != "state":
        raise ValueError(f"未知命令: {name}")
    return {"message": message, "state": snapshot()}


def main() -> None:
    for line in sys.stdin:
        request: dict[str, Any] | None = None
        try:
            request = json.loads(line)
            response = apply(request)
            response["id"] = request.get("id")
            print(json.dumps(response, ensure_ascii=False), flush=True)
        except Exception as exc:
            print(json.dumps({"id": request.get("id") if request else None, "error": str(exc)}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
