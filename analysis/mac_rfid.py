"""Decode YX RFID responses observed on Q1A-SS RFCOMM."""
from __future__ import annotations

import base64
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qsl

_PUBLIC_KEYS = {
    "default": "MDIwEAYHKoZIzj0CAQYFK4EEAAYDHgAEss/PBPlpXxt586pS4ei7ShbbK6EN0f7AVEusbg==",
    "t": "MDIwEAYHKoZIzj0CAQYFK4EEAAYDHgAEMmGYgEaISZ3z2RdAoSh4lAyWvBFxzHH9oLc9aw==",
}


@dataclass(frozen=True)
class RFIDResponse:
    status: int
    tag_id: str | None = None
    tag_count: str | None = None
    fields: dict[str, str] | None = None


def parse_rfid_response(data: bytes) -> RFIDResponse:
    """Parse FA/status/length + UTF-8 pipe-delimited metadata response."""
    start = data.find(b"\xfa")
    if start < 0 or len(data) < start + 2:
        raise ValueError("RFID response marker/status missing")
    status = data[start + 1]
    if status == 0:
        return RFIDResponse(status=0)
    if status != 1 or len(data) < start + 3:
        raise ValueError("unsupported or truncated RFID response")
    declared = data[start + 2]
    if declared < 3 or len(data) < start + declared:
        raise ValueError("truncated RFID payload")
    payload = data[start + 3 : start + declared].decode("utf-8", errors="strict")
    parts = payload.split("|", 2)
    if len(parts) != 3 or not parts[0] or not parts[1]:
        raise ValueError("invalid RFID metadata record")
    fields = dict(parse_qsl(parts[2], keep_blank_values=True, strict_parsing=True))
    return RFIDResponse(status=1, tag_id=parts[0], tag_count=parts[1], fields=fields)


def verify_signature(response: RFIDResponse) -> bool | None:
    """Verify the app's SHA256withECDSA signature with its embedded public key."""
    if response.status != 1 or not response.fields:
        return None
    signature = response.fields.get("u")
    if not signature:
        return False
    selector = response.fields.get("e")
    key_der = base64.b64decode(_PUBLIC_KEYS["t" if selector == "t" else "default"], validate=True)
    sig_der = base64.b64decode(signature, validate=True)
    with tempfile.TemporaryDirectory(prefix="q1ass-rfid-") as tmp:
        root = Path(tmp)
        key_path = root / "key.der"
        pem_path = root / "key.pem"
        sig_path = root / "signature.der"
        message_path = root / "message.bin"
        key_path.write_bytes(key_der)
        sig_path.write_bytes(sig_der)
        message_path.write_bytes((response.tag_id or "").encode("utf-8"))
        converted = subprocess.run(
            ["openssl", "pkey", "-pubin", "-inform", "DER", "-in", str(key_path), "-out", str(pem_path)],
            capture_output=True,
            check=False,
        )
        if converted.returncode:
            raise RuntimeError("OpenSSL could not load embedded public key")
        checked = subprocess.run(
            ["openssl", "dgst", "-sha256", "-verify", str(pem_path), "-signature", str(sig_path), str(message_path)],
            capture_output=True,
            check=False,
        )
        return checked.returncode == 0
