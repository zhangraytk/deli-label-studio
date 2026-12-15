#!/usr/bin/env python3
"""Typed macOS CLI operations for the verified Q1A-SS YX RFID query."""
from __future__ import annotations

import argparse
import os
import re
import select
import subprocess
import sys
import time
from pathlib import Path

try:
    from .q1a_ss_capture import build_image_job, decode_image_job, density_command
except ImportError:
    from q1a_ss_capture import build_image_job, decode_image_job, density_command

if __package__:
    from .device_session import device_session, session_subprocess_args
    from .mac_rfid import parse_rfid_response, verify_signature
else:
    from device_session import device_session, session_subprocess_args
    from mac_rfid import parse_rfid_response, verify_signature

ROOT = Path(__file__).resolve().parent
SPP = ROOT / "mac-spp"
RX_LINE = re.compile(r"^RX\s+\d+:((?:\s+[0-9A-Fa-f]{2})+)$")


def _safe(value: str | None) -> str:
    if value is None:
        return "unknown"
    return "".join(ch if ch.isprintable() and ch not in "\r\n\t=" else "_" for ch in value)[:80]


def _find_serial_port(address: str | None, name: str | None) -> str | None:
    # Serial names do not prove a Bluetooth address. Never infer identity from
    # an address suffix, even when only one matching port currently exists.
    if address or not name or Path(name).name != name:
        return None
    candidates = []
    if name:
        candidates.append(f"/dev/cu.{name.replace(' ', '_').replace(':', '-')}")
        candidates.append(f"/dev/cu.{name.replace(' ', '-').replace(':', '-')}")
    # A generic Q1A fallback can send a job to a different user's printer.
    matches = {c for c in candidates if os.path.exists(c) and "Bluetooth-Incoming-Port" not in c}
    return next(iter(matches)) if len(matches) == 1 else None


def _send_via_serial_port(port: str, job: bytes, wait: int, density: int = 1) -> int:
    try:
        import fcntl
        fd = os.open(port, os.O_RDWR | os.O_NOCTTY)
        fcntl.fcntl(fd, fcntl.F_SETFL, os.O_NONBLOCK)
    except Exception as exc:
        print(f"serial-port open failed: {exc}", file=sys.stderr)
        return 4
    try:
        time.sleep(0.15)
        print("CHANNEL_OPENED")
        os.write(fd, density_command(density))
        buf = bytearray()
        t0 = time.time()
        init_ok = False
        init_fd01 = False
        while time.time() - t0 < max(3.5, float(wait)):
            r, _, _ = select.select([fd], [], [], 0.1)
            if r:
                chunk = os.read(fd, 256)
                if chunk:
                    buf.extend(chunk)
                    if not init_fd01 and b"\xfd\x01" in buf:
                        print("PRINT_EVENT_FD01_INIT", flush=True)
                        init_fd01 = True
                    if b"\x4f\x4b" in buf:
                        init_ok = True
                        break
        if not init_ok:
            print("ACK not confirmed (timeout or cancellation); second stage was not sent", file=sys.stderr)
            return 7
        print("EXPECTED_ACK_RECEIVED", flush=True)

        # Send image payload
        off = 0
        while off < len(job):
            chunk = job[off : off + 2048]
            try:
                written = os.write(fd, chunk)
            except OSError as exc:
                print(f"serial-port image write failed: {exc}", file=sys.stderr)
                return 8
            if written <= 0:
                return 8
            off += written
        print("IMAGE_PAYLOAD_SENT", flush=True)

        # Wait for final ACK
        buf = bytearray()
        t1 = time.time()
        final_ok = False
        image_fd01 = False
        while time.time() - t1 < max(4.0, float(wait)):
            r, _, _ = select.select([fd], [], [], 0.1)
            if r:
                chunk = os.read(fd, 256)
                if chunk:
                    buf.extend(chunk)
                    if not image_fd01 and b"\xfd\x01" in buf:
                        print("PRINT_EVENT_FD01_IMAGE", flush=True)
                        image_fd01 = True
                    if b"\x4f\x4b" in buf:
                        final_ok = True
                        break
        if not final_ok:
            print("final ACK not confirmed (timeout or cancellation)", file=sys.stderr)
            return 8
        print("FINAL_ACK_RECEIVED")
        return 0
    finally:
        try:
            os.close(fd)
        except Exception:
            pass


def _query_rfid_serial(port: str, wait: int) -> list[bytes]:
    try:
        import fcntl
        fd = os.open(port, os.O_RDWR | os.O_NOCTTY)
        fcntl.fcntl(fd, fcntl.F_SETFL, os.O_NONBLOCK)
    except Exception:
        return []
    try:
        time.sleep(0.15)
        os.write(fd, bytes.fromhex("1A 1F 02"))
        buf = bytearray()
        t0 = time.time()
        while time.time() - t0 < max(2.5, float(wait)):
            r, _, _ = select.select([fd], [], [], 0.1)
            if r:
                chunk = os.read(fd, 256)
                if chunk:
                    buf.extend(chunk)
                    start = buf.find(b"\xfa")
                    if start >= 0 and len(buf) >= start + 2:
                        if buf[start + 1] == 0:
                            break
                        if len(buf) >= start + 3 and len(buf) >= start + buf[start + 2]:
                            break
        if buf:
            return [bytes(buf)]
        return []
    finally:
        try:
            os.close(fd)
        except Exception:
            pass


def query_rfid(address: str | None, name: str | None, channel: int, wait: int) -> int:
    try:
        with device_session(inherit=True) as session_fd:
            return _query_rfid(address, name, channel, wait, session_fd=session_fd)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 6


def _query_rfid(address: str | None, name: str | None, channel: int, wait: int, *, session_fd: int) -> int:
    packets = []
    # 1. Try mac-spp
    if SPP.is_file():
        target = ["--address", address] if address else ["--name", name]
        command = [str(SPP), *target, "--channel", str(channel), "--hex", "1A 1F 02", "--write", "--wait", str(wait)]
        try:
            result = subprocess.run(command, capture_output=True, text=True, check=False, timeout=wait + 15,
                                    **session_subprocess_args(session_fd))
            if result.returncode == 0:
                for line in result.stdout.splitlines():
                    match = RX_LINE.match(line)
                    if match:
                        packets.append(bytes.fromhex(match.group(1)))
        except Exception:
            pass

    # 2. Fall back to serial port if mac-spp produced no packets
    if not packets:
        port = _find_serial_port(address, name)
        if port:
            packets = _query_rfid_serial(port, wait)

    if not packets:
        print("rfid-status=timeout-or-empty")
        return 4
    try:
        response = parse_rfid_response(b"".join(packets))
    except (ValueError, UnicodeError) as exc:
        print(f"rfid-status=decode-error ({exc})", file=sys.stderr)
        return 5
    print(f"rfid-status={'tag' if response.status else 'empty'}")
    if response.status == 0:
        return 0
    fields = response.fields or {}
    try:
        signature_ok = verify_signature(response)
        signature_state = "valid" if signature_ok else "invalid-or-missing"
    except (OSError, RuntimeError, ValueError):
        signature_state = "unverified"
    print(f"paper-type={_safe(fields.get('t'))}")
    print(f"model={_safe(fields.get('p'))}")
    print(f"size-mm={_safe(fields.get('s'))}")
    print(f"width-mm={_safe(fields.get('w'))}")
    print(f"height-mm={_safe(fields.get('h'))}")
    print(f"color={_safe(fields.get('c'))}")
    print(f"signature={signature_state}")
    print("tag-id=<redacted>")
    return 0


def _rasterize_image(path: Path) -> bytes:
    try:
        from PIL import Image, ImageOps
    except ImportError as exc:
        raise RuntimeError("Pillow is required for PNG/JPEG input") from exc
    with Image.open(path) as source:
        image = ImageOps.grayscale(source)
        if image.size != (96, 224):
            raise ValueError(f"input must be exactly 96x224 pixels; got {image.width}x{image.height}")
        # Captured raster uses 1 bits for black dots, MSB-first; white is 0.
        pixels = image.load()
        packed = bytearray()
        for y in range(224):
            for xb in range(12):
                byte = 0
                for bit in range(8):
                    if pixels[xb * 8 + bit, y] < 128:
                        byte |= 1 << (7 - bit)
                packed.append(byte)
        return bytes(packed)


def image_job(path: Path) -> bytes:
    return build_image_job(_rasterize_image(path))


def print_image(address: str | None, name: str | None, channel: int, wait: int, image: Path, send: bool, density: int = 1) -> int:
    try:
        init = density_command(density)
        job = image_job(image)
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"image-encode failed: {exc}", file=sys.stderr)
        return 2
    print(f"profile=A1Z100-captured-v1 raster=96x224 job-bytes={len(job)}")
    if not send:
        print("DRY-RUN: no RFCOMM connection/write; pass --send to print exactly one image job")
        print(job.hex(" "))
        return 0
    if not SPP.is_file():
        print("analysis/mac-spp is missing; build it first", file=sys.stderr)
        return 2
    try:
        with device_session(inherit=True) as session_fd:
            return _send_image_job(address, name, channel, wait, job, init, density, session_fd=session_fd)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 6


def _send_image_job(address: str | None, name: str | None, channel: int, wait: int,
                    job: bytes, init: bytes, density: int, *, session_fd: int) -> int:
    target = ["--address", address] if address else ["--name", name]
    command = [
        str(SPP), *target, "--channel", str(channel),
        "--hex", init.hex(" "), "--expect-hex", "4F 4B",
        "--then-hex", job.hex(" "), "--write", "--brief", "--close-after-ack", "--observe-fd01", "--wait", str(wait),
    ]
    try:
        result = subprocess.run(command, capture_output=True, text=True, check=False, timeout=wait * 2 + 15,
                                **session_subprocess_args(session_fd))
        # Once the channel is open, fallback could send a second copy of an
        # image whose final ACK was lost. Codes 3 and 4 precede any write.
        if result.returncode not in (3, 4):
            print(result.stdout, end="")
            if result.stderr:
                print(result.stderr, file=sys.stderr, end="")
            return result.returncode
    except subprocess.TimeoutExpired as exc:
        for data, stream in ((exc.stdout, sys.stdout), (exc.stderr, sys.stderr)):
            if data:
                print(data.decode(errors="replace"), file=stream, end="")
        print("print failed: RFCOMM client timed out", file=sys.stderr)
        return 6

    # Try direct serial only after RFCOMM failed before writing.
    port = _find_serial_port(address, name)
    if port:
        rc = _send_via_serial_port(port, job, wait, density)
        return rc

    print(result.stdout, end="")
    if result.stderr:
        print(result.stderr, file=sys.stderr, end="")
    return result.returncode


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="operation", required=True)
    status = sub.add_parser("status", aliases=["rfid"], help="read and redact Q1A-SS media/status via RFID")
    target = status.add_mutually_exclusive_group(required=True)
    target.add_argument("--address")
    target.add_argument("--name")
    status.add_argument("--channel", type=int, default=1, choices=range(1, 31))
    status.add_argument("--wait", type=int, default=3, choices=range(1, 61))

    printing = sub.add_parser("print-image", help="encode a single captured-profile image job; dry-run unless --send")
    print_target = printing.add_mutually_exclusive_group(required=True)
    print_target.add_argument("--address")
    print_target.add_argument("--name")
    printing.add_argument("--channel", type=int, default=1, choices=range(1, 31))
    printing.add_argument("--wait", type=int, default=3, choices=range(1, 61))
    printing.add_argument("--image", type=Path, required=True)
    printing.add_argument("--density", type=int, default=1, choices=(1,))
    printing.add_argument("--send", action="store_true", help="explicitly transmit one job; may physically print")
    args = parser.parse_args()
    if args.operation in ("status", "rfid"):
        return query_rfid(args.address, args.name, args.channel, args.wait)
    return print_image(args.address, args.name, args.channel, args.wait, args.image, args.send, args.density)


if __name__ == "__main__":
    raise SystemExit(main())
