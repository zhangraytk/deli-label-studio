from __future__ import annotations

import base64
import json
import sys
import traceback
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from labelprinter import core

SERVER = "deli-label-printer"
VERSION = "1.0.0"

TOOLS = [
    {"name": "scan", "description": "List paired/recent Bluetooth printers.", "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "status", "description": "Read printer RFID/media status without printing.", "inputSchema": {"type": "object", "properties": {"target": {"type": "string"}, "channel": {"type": "integer", "default": 1}, "wait": {"type": "integer", "default": 5}}, "required": ["target"], "additionalProperties": False}},
    {"name": "preview", "description": "Render text or local image into a 96x224 monochrome PNG preview.", "inputSchema": {"type": "object", "properties": {"type": {"type": "string", "enum": ["text", "image"]}, "text": {"type": "string"}, "image_path": {"type": "string"}, "font_size": {"type": "integer", "default": 18}, "threshold": {"type": "integer", "default": 160}}, "additionalProperties": False}},
    {"name": "text", "description": "Render text into a 96x224 monochrome PNG preview; returns base64 PNG.", "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}, "font_size": {"type": "integer", "default": 18}}, "required": ["text"], "additionalProperties": False}},
    {"name": "image", "description": "Render a local image into a 96x224 monochrome PNG preview; returns base64 PNG.", "inputSchema": {"type": "object", "properties": {"image_path": {"type": "string"}, "threshold": {"type": "integer", "default": 160}}, "required": ["image_path"], "additionalProperties": False}},
    {"name": "print", "description": "Print one text or image label; requires send=true after user confirmation.", "inputSchema": {"type": "object", "properties": {"target": {"type": "string"}, "text": {"type": "string"}, "image_path": {"type": "string"}, "font_size": {"type": "integer", "default": 18}, "threshold": {"type": "integer", "default": 160}, "channel": {"type": "integer", "default": 1}, "wait": {"type": "integer", "default": 8}, "send": {"type": "boolean", "default": False}}, "required": ["target"], "additionalProperties": False}},
]


def _result(value: Any) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}]}


def call_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name in {"scan", "scan_printers"}:
        return _result(core.scan_printers())
    if name in {"status", "printer_status"}:
        return _result(core.printer_status(args["target"], int(args.get("channel", 1)), int(args.get("wait", 5))))
    if name in {"preview", "text", "image", "preview_text", "preview_image"}:
        if name in {"text", "preview_text"}:
            png = core.render_text(args["text"], int(args.get("font_size", 18)))
        elif name in {"image", "preview_image"}:
            png = core.render_image(args["image_path"], int(args.get("threshold", 160)))
        else:
            png = core.preview(args)
        if isinstance(png, Path):
            png = png.read_bytes()
        return {"content": [{"type": "image", "data": base64.b64encode(png).decode("ascii"), "mimeType": "image/png"}]}
    if name in {"print", "print_text", "print_image"}:
        if args.get("send") is not True and args.get("confirmed") is not True:
            return _result({"state": "dry_run", "transmitted": False, "acknowledged": False, "message": "Set send=true only after user confirmation."})
        if args.get("text") is not None:
            png = core.render_text(args["text"], int(args.get("font_size", 18)))
        elif args.get("image_path"):
            png = core.render_image(args["image_path"], int(args.get("threshold", 160)))
        else:
            raise ValueError("print requires text or image_path")
        if isinstance(png, Path):
            png = png.read_bytes()
        return _result(core.print_png(png, args["target"], int(args.get("channel", 1)), int(args.get("wait", 8)), True))
    raise ValueError(f"unknown tool: {name}")


def handle(message: dict[str, Any]) -> dict[str, Any] | None:
    method = message.get("method")
    request_id = message.get("id")
    if method == "notifications/initialized":
        return None
    if method == "initialize":
        return {"jsonrpc": "2.0", "id": request_id, "result": {"protocolVersion": "2024-11-05", "capabilities": {"tools": {"listChanged": False}}, "serverInfo": {"name": SERVER, "version": VERSION}}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": request_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": request_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        params = message.get("params", {})
        try:
            result = call_tool(params["name"], params.get("arguments", {}))
            return {"jsonrpc": "2.0", "id": request_id, "result": result}
        except Exception as exc:
            return {"jsonrpc": "2.0", "id": request_id, "result": {"isError": True, "content": [{"type": "text", "text": f"{type(exc).__name__}: {exc}"}]}}
    if request_id is not None:
        return {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}
    return None


def main() -> None:
    for line in sys.stdin:
        try:
            message = json.loads(line)
            response = handle(message)
            if response is not None:
                sys.stdout.write(json.dumps(response, ensure_ascii=False, separators=(",", ":")) + "\n")
                sys.stdout.flush()
        except Exception as exc:
            sys.stderr.write(f"MCP request error: {exc}\n")
            sys.stderr.flush()


if __name__ == "__main__":
    main()
