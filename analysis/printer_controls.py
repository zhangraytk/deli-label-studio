"""Q1A-SS A1Z100 / YX ESC controls reconstructed from the matching SDK path.

Standalone feed is experimental. Transport ACKs do not measure paper movement.
"""
from __future__ import annotations

ENABLE = bytes.fromhex("10 FF F1 02")
DISABLE = bytes.fromhex("10 FF F1 45")


def feed_job(dots: int) -> bytes:
    # Bound this experimental UI operation to at most the app's 80-dot feed.
    # This is an application limit, not a claim about the firmware's limits.
    if type(dots) is not int or not 1 <= dots <= 80:
        raise ValueError("走纸须为 1 到 80 点的整数")
    return ENABLE + bytes((0x1B, 0x4A, dots)) + DISABLE
