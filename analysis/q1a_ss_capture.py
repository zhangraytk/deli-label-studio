"""Byte-exact parser/builder for the observed Q1A-SS A1Z100 image job.

This is a captured-profile codec, not a general Q1A firmware specification.
Only its 96x224 raster dimensions and fixed envelope are supported.
"""
from __future__ import annotations

from dataclasses import dataclass

INIT = bytes.fromhex("10 ff 10 00 01")
INIT_ACK = b"OK"
HEADER = bytes.fromhex("10 ff f1 02 1f 11 51 1b 4a 08 1d 76 30 00 0c 00 e0 00")
FOOTER = bytes.fromhex("1d 0c 1f 11 50 10 ff f1 45")
WIDTH_BYTES = 12
HEIGHT = 224
RASTER_SIZE = WIDTH_BYTES * HEIGHT


def density_command(level: int = 1) -> bytes:
    """Keep the captured default until the official level mapping is verified."""
    if type(level) is not int or level != 1:
        raise ValueError("浓度档位映射尚未确认，目前只支持默认值 1")
    return bytes((0x10, 0xFF, 0x10, 0, level))


@dataclass(frozen=True)
class CapturedImageJob:
    header: bytes
    raster: bytes
    footer: bytes

    @property
    def width_pixels(self) -> int:
        return WIDTH_BYTES * 8

    @property
    def height_pixels(self) -> int:
        return HEIGHT

    def encode(self) -> bytes:
        if len(self.header) != len(HEADER) or len(self.raster) != RASTER_SIZE or len(self.footer) != len(FOOTER):
            raise ValueError("captured Q1A-SS profile requires a 96x224 1-bit raster")
        return self.header + self.raster + self.footer


def decode_image_job(data: bytes) -> CapturedImageJob:
    expected = len(HEADER) + RASTER_SIZE + len(FOOTER)
    if len(data) != expected:
        raise ValueError(f"expected {expected} bytes, got {len(data)}")
    if data[:len(HEADER)] != HEADER:
        raise ValueError("unknown Q1A-SS image envelope; refusing to infer a new command")
    if data[-len(FOOTER):] != FOOTER:
        raise ValueError("captured image footer mismatch")
    return CapturedImageJob(HEADER, data[len(HEADER):-len(FOOTER)], FOOTER)


def build_image_job(raster: bytes) -> bytes:
    """Wrap an MSB-first row-padded 96x224 raster in the observed envelope."""
    return CapturedImageJob(HEADER, raster, FOOTER).encode()


def captured_job_sequence(image_job: bytes) -> tuple[bytes, bytes, bytes]:
    """Return init request, expected two-byte ACK, and image transfer as stages."""
    decode_image_job(image_job)
    return INIT, INIT_ACK, image_job
