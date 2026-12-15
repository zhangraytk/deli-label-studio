from __future__ import annotations

import io
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont, ImageOps

from analysis.device_session import device_session, session_subprocess_args

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "analysis" / "mac_cli.py"
WIDTH, HEIGHT = 96, 224


def _validate_connection(target: str, channel: int, wait: int) -> None:
    if not isinstance(target, str) or not target.strip():
        raise ValueError("请先选择打印机")
    if type(channel) is not int or not 1 <= channel <= 30:
        raise ValueError("RFCOMM 通道须为 1 到 30 的整数")
    if type(wait) is not int or not 1 <= wait <= 30:
        raise ValueError("等待时间须为 1 到 30 秒的整数")


def feed_paper(target: str, dots: int = 8, *, send: bool = False) -> dict[str, Any]:
    from analysis.mac_cli import SPP
    from analysis.printer_controls import feed_job
    from analysis.q1a_ss_capture import INIT

    _validate_connection(target, 1, 5)
    payload = feed_job(dots)
    if send is not True:
        return {"state": "dry_run", "transmitted": False, "dots": dots, "experimental": True}
    command = [str(SPP), *_target_args(target.strip()), "--channel", "1",
               "--hex", INIT.hex(" "), "--expect-hex", "4F 4B",
               "--then-hex", payload.hex(" "), "--write", "--brief",
               "--close-after-ack", "--observe-fd01", "--wait", "5"]
    with device_session() as session_fd:
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=30,
                                    **session_subprocess_args(session_fd))
        except FileNotFoundError:
            return {"state": "not_transmitted", "transmitted": False,
                    "message": "缺少蓝牙工具，请先运行构建脚本", "physical_result": "unknown"}
        except subprocess.TimeoutExpired as exc:
            output = exc.stdout or b""
            if isinstance(output, bytes):
                output = output.decode(errors="replace")
            return {"state": "sent_unconfirmed", "transmitted": "IMAGE_PAYLOAD_SENT" in output,
                    "message": "走纸操作超时，可能已执行；请核对纸张位置后再操作", "physical_result": "unknown"}
    output = result.stdout + result.stderr
    acknowledged = "FINAL_ACK_RECEIVED" in output
    transmitted = acknowledged or "IMAGE_PAYLOAD_SENT" in output
    return {"state": "acknowledged" if acknowledged else ("sent_unconfirmed" if transmitted else "not_transmitted"),
            "transmitted": transmitted, "transport_exit_code": result.returncode,
            "physical_result": "unknown", "dots": dots, "experimental": True,
            "message": ("打印机已确认走纸指令，请核对纸张位置" if acknowledged else
                        "走纸结果未确认，请核对纸张位置后再操作" if transmitted else
                        "走纸指令未确认发送，请检查连接；再次操作前请先核对纸张位置")}


def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/STHeiti Light.ttc",
        "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    ]
    for candidate in candidates:
        if Path(candidate).exists():
            return ImageFont.truetype(candidate, size=size)
    return ImageFont.load_default()


def _png(image: Image.Image) -> bytes:
    stream = io.BytesIO()
    image.save(stream, format="PNG")
    return stream.getvalue()


def _save_or_return(png: bytes, output: str | Path | None) -> bytes | Path:
    if output is None:
        return png
    target = Path(output)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(png)
    return target


def render_text(text: str, font_size: int = 18, output: str | Path | None = None) -> bytes | Path:
    if not text.strip():
        raise ValueError("标签文字不能为空")
    # Layout is composed in landscape and rotated into the printer's captured portrait raster.
    layout = Image.new("L", (224, 96), 255)
    draw = ImageDraw.Draw(layout)
    font = _font(max(8, min(48, int(font_size))))
    lines: list[str] = []
    for paragraph in text.splitlines() or [text]:
        current = ""
        for char in paragraph:
            if draw.textbbox((0, 0), current + char, font=font)[2] <= 216:
                current += char
            else:
                if current:
                    lines.append(current)
                current = char
        lines.append(current)
    y = 4
    for line in lines:
        draw.text((4, y), line, font=font, fill=0)
        y += max(font_size + 2, draw.textbbox((0, 0), line or " ", font=font)[3] + 2)
        if y >= 96:
            break
    return _save_or_return(_png(layout.rotate(90, expand=True)), output)


def render_image(path: str | Path, threshold: int = 160, output: str | Path | None = None) -> bytes | Path:
    if not 1 <= int(threshold) <= 254:
        raise ValueError("threshold must be between 1 and 254")
    with Image.open(path) as source:
        image = ImageOps.grayscale(source)
        image.thumbnail((224, 96), Image.Resampling.LANCZOS)
        canvas = Image.new("L", (224, 96), 255)
        canvas.paste(image, ((224 - image.width) // 2, (96 - image.height) // 2))
        raster = canvas.point(lambda pixel: 0 if pixel < int(threshold) else 255).rotate(90, expand=True)
        return _save_or_return(_png(raster), output)


def preview(data: dict[str, Any]) -> bytes:
    kind = data.get("type")
    if kind == "text" or "text" in data:
        result = render_text(str(data["text"]), int(data.get("font_size", 18)))
    elif kind == "image" or "image_path" in data:
        result = render_image(str(data["image_path"]), int(data.get("threshold", 160)))
    else:
        raise ValueError("需要提供 type=text/text 或 type=image/image_path")
    if isinstance(result, Path):
        return result.read_bytes()
    return result


def scan_printers() -> list[dict[str, Any]]:
    """Scan for paired and available Bluetooth devices, prioritizing label printers."""
    devices: list[dict[str, Any]] = []
    # 1. Native macOS SPBluetoothDataType query (fast, safe from sandboxing, returns paired/connected devices)
    try:
        result = subprocess.run(
            ["system_profiler", "-json", "SPBluetoothDataType"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if result.returncode == 0 and result.stdout.strip():
            import json
            data = json.loads(result.stdout)
            seen_addresses: set[str] = set()
            for controller in data.get("SPBluetoothDataType", []):
                for group, is_connected in (("device_connected", True), ("device_not_connected", False)):
                    for item in controller.get(group, []):
                        for dev_name, info in item.items():
                            raw_addr = info.get("device_address", "").strip()
                            norm_addr = raw_addr.replace("-", ":").upper()
                            key = norm_addr or dev_name
                            if not key or key in seen_addresses:
                                continue
                            seen_addresses.add(key)
                            minor = str(info.get("device_minorType", ""))
                            name_lower = dev_name.lower()
                            is_printer = (
                                "q1a" in name_lower
                                or "deli" in name_lower
                                or "funlabel" in name_lower
                                or "print" in name_lower
                                or "imaging device" in minor.lower()
                            )
                            devices.append({
                                "address": norm_addr or raw_addr,
                                "name": dev_name,
                                "connected": is_connected,
                                "minor_type": minor,
                                "rssi": info.get("device_rssi", ""),
                                "is_printer": is_printer,
                            })
    except Exception:
        pass

    # 2. Fallback to mac-spp if system_profiler returned nothing
    if not devices:
        spp_path = ROOT / "analysis" / "mac-spp"
        if spp_path.exists():
            try:
                result = subprocess.run([str(spp_path), "--scan"], capture_output=True, text=True, timeout=12)
                if result.returncode == 0:
                    for line in result.stdout.splitlines():
                        fields = line.split("\t", 1)
                        if len(fields) == 2:
                            addr = fields[0].replace("-", ":").upper().strip()
                            nm = fields[1].strip()
                            name_lower = nm.lower()
                            is_printer = "q1a" in name_lower or "deli" in name_lower or "print" in name_lower
                            devices.append({
                                "address": addr,
                                "name": nm,
                                "connected": False,
                                "minor_type": "Imaging Device" if is_printer else "",
                                "rssi": "",
                                "is_printer": is_printer,
                            })
            except Exception:
                pass

    # Sort: Printers first, then connected devices, then by name
    devices.sort(
        key=lambda d: (
            0 if d.get("is_printer") else 1,
            0 if d.get("connected") else 1,
            d.get("name", "").lower(),
        )
    )
    return devices


def _target_args(target: str) -> list[str]:
    if not target.strip():
        raise ValueError("printer address or name is required")
    if ":" in target or (len(target.split("-")) == 6 and all(len(part) == 2 for part in target.split("-"))):
        return ["--address", target]
    return ["--name", target]


def printer_status(target: str, channel: int = 1, wait: int = 5) -> dict[str, Any]:
    _validate_connection(target, channel, wait)
    with device_session() as session_fd:
        return _printer_status(target.strip(), channel, wait, session_fd=session_fd)


def _printer_status(target: str, channel: int, wait: int, *, session_fd: int) -> dict[str, Any]:
    from analysis.mac_rfid import parse_rfid_response, verify_signature
    from analysis.mac_cli import SPP, RX_LINE

    target_args = _target_args(target)
    command = [str(SPP), *target_args, "--channel", str(channel), "--hex", "1A 1F 02", "--write", "--wait", str(wait)]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=wait + 15,
                                **session_subprocess_args(session_fd))
    except FileNotFoundError:
        return {"connected": False, "rfid": "unavailable", "detail": "缺少蓝牙工具，请先运行构建脚本"}
    except subprocess.TimeoutExpired:
        return {"connected": False, "rfid": "timeout_or_empty", "detail": "蓝牙查询超时，请检查打印机电源和配对状态"}
    packets = []
    for line in result.stdout.splitlines():
        match = RX_LINE.match(line)
        if match:
            packets.append(bytes.fromhex(match.group(1)))
    if not packets:
        try:
            from analysis.mac_cli import _find_serial_port, _query_rfid_serial
            address = target_args[1] if target_args[0] == "--address" else None
            name = target_args[1] if target_args[0] == "--name" else None
            port = _find_serial_port(address, name)
            if port:
                packets = _query_rfid_serial(port, wait)
        except Exception:
            pass
    if not packets:
        return {"connected": result.returncode == 0, "rfid": "timeout_or_empty", "detail": result.stderr.strip()}
    try:
        response = parse_rfid_response(b"".join(packets))
    except (ValueError, UnicodeError) as exc:
        return {"connected": True, "rfid": "decode_error", "detail": str(exc)}
    if response.status == 0:
        return {"connected": True, "rfid": "empty"}
    fields = response.fields or {}
    try:
        signature = verify_signature(response)
    except (OSError, RuntimeError, ValueError):
        signature = None
    return {"connected": True, "rfid": "tag", "media": {key: fields.get(key) for key in ("t", "p", "s", "w", "h", "c")}, "signature": signature}


def print_png(png: bytes, target: str, channel: int = 1, wait: int = 8, confirmed: bool = False) -> dict[str, Any]:
    if confirmed is not True:
        raise ValueError("Printing moves physical media; set confirmed=true after user confirmation")
    image = Image.open(io.BytesIO(png)).convert("L")
    if image.size != (WIDTH, HEIGHT):
        raise ValueError("rendered image must be 96x224 pixels")
    with tempfile.TemporaryDirectory(prefix="deli-label-") as temp:
        path = Path(temp) / "label.png"
        image.save(path)
        _validate_connection(target, channel, wait)
        with device_session() as session_fd:
            result = subprocess.run(
                [sys.executable, str(CLI), "print-image", *_target_args(target), "--channel", str(channel), "--image", str(path), "--send", "--wait", str(wait)],
                capture_output=True, text=True, timeout=wait * 2 + 20,
                **session_subprocess_args(session_fd),
            )
    output = result.stdout + result.stderr
    cancelled = "FD 01" in output or "PRINT_CANCELLED" in output or "PRINT_EVENT_FD01_" in output
    return {
        "transport_exit_code": result.returncode,
        "initialized": "EXPECTED_ACK_RECEIVED" in output,
        "device_event_fd01": cancelled,
        "final_ack": "FINAL_ACK_RECEIVED" in output,
        "physical_result": "unknown",
        "detail": output[-3000:],
    }


def print_image(image_path: str | Path, *, address: str | None = None, name: str | None = None, channel: int = 1, wait: int = 8, send: bool = False, density: int = 1) -> dict[str, Any]:
    from analysis.q1a_ss_capture import density_command
    density_command(density)
    target = address or name
    _validate_connection(target, channel, wait)
    if not send:
        return {"state": "dry_run", "transmitted": False, "acknowledged": False, "events": [], "image": str(image_path)}
    args = [sys.executable, str(CLI), "print-image", *_target_args(target), "--channel", str(channel), "--image", str(image_path), "--wait", str(wait), "--density", str(density)]
    if send:
        args.append("--send")
    with device_session() as session_fd:
        result = subprocess.run(args, capture_output=True, text=True, timeout=wait * 2 + 20,
                                **session_subprocess_args(session_fd))
    output = result.stdout + result.stderr
    events = ["FD01"] if "FD 01" in output or "PRINT_CANCELLED" in output or "PRINT_EVENT_FD01_" in output else []
    acknowledged = "FINAL_ACK_RECEIVED" in output
    stopped_before_image = result.returncode in (2, 3, 4, 7)
    # An image may already be on paper when its final ACK is lost.
    transmitted = acknowledged or (not stopped_before_image and "EXPECTED_ACK_RECEIVED" in output)
    if acknowledged:
        state = "acknowledged"
    elif stopped_before_image:
        state = "not_transmitted"
    else:
        state = "sent_unconfirmed"
    return {
        "state": state,
        "transmitted": transmitted,
        "acknowledged": acknowledged,
        "events": events,
        "image_sent_with_fd01": "IMAGE_PAYLOAD_SENT" in output and "PRINT_EVENT_FD01_IMAGE" in output,
        "physical_result": "unknown",
        "transport_exit_code": result.returncode,
        "detail": output[-3000:],
    }
