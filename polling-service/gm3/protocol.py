"""GM3 protocol — frame encoding/decoding and CRC for ecoMAX 360i controllers."""

import struct
from dataclasses import dataclass, field
from typing import Optional

from .const import (
    FRAME_START,
    FRAME_STOP,
    TYPE_MAP,
)


def compute_crc16(data: bytes) -> int:
    """CRC-16/XMODEM over the frame body (LEN through end of DATA)."""
    crc = 0x0000
    poly = 0x1021
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = (crc << 1) ^ poly
            else:
                crc <<= 1
            crc &= 0xFFFF
    return crc


@dataclass
class GM3Frame:
    """A single GM3 protocol frame."""

    dest: int = 0
    src: int = 0
    cmd: int = 0
    data: bytes = b""

    def to_bytes(self) -> bytes:
        """Serialize frame to wire format."""
        body = struct.pack("<HHB", self.dest, self.src, self.cmd) + self.data
        length = len(body)
        header = struct.pack("<BH", FRAME_START, length)
        crc = compute_crc16(struct.pack("<H", length) + body)
        return header + body + struct.pack(">H", crc) + bytes([FRAME_STOP])

    @classmethod
    def from_bytes(cls, raw: bytes) -> Optional["GM3Frame"]:
        """Deserialize frame from wire bytes. Returns None if invalid."""
        if len(raw) < 8:
            return None
        if raw[0] != FRAME_START:
            return None
        if raw[-1] != FRAME_STOP:
            return None

        length = struct.unpack("<H", raw[1:3])[0]
        expected_total = length + 6  # start(1) + len(2) + body(length) + crc(2) + stop(1)

        if len(raw) < expected_total:
            return None

        body = raw[3 : 3 + length]
        crc_received = struct.unpack(">H", raw[3 + length : 5 + length])[0]
        crc_computed = compute_crc16(raw[1 : 3 + length])

        if crc_received != crc_computed:
            return None

        if length < 5:
            return None

        dest, src, cmd = struct.unpack("<HHB", body[:5])
        data = body[5:]

        return cls(dest=dest, src=src, cmd=cmd, data=data)


@dataclass
class GM3Parameter:
    """A discovered parameter from the ecoMAX controller."""

    id: int = 0
    name: str = ""
    slug: str = ""
    unit: str = ""
    type_id: int = 0
    type_name: str = ""
    exponent: int = 0
    readable: bool = False
    writable: bool = False

    def decode_value(self, raw: bytes):
        """Decode a raw value according to the parameter's type."""
        if self.type_id == 12:  # STRING
            return raw.split(b"\x00", 1)[0].decode("latin-1", errors="replace")

        type_info = TYPE_MAP.get(self.type_id)
        if not type_info:
            return raw

        _, fmt, size = type_info
        if fmt and len(raw) >= size:
            value = struct.unpack(fmt, raw[:size])[0]
            if self.exponent != 0:
                value = value * (10 ** self.exponent)
            # Round floats to avoid floating point noise
            if isinstance(value, float):
                value = round(value, 3)
            return value
        return raw

    def encode_value(self, value) -> bytes:
        """Encode a value for writing to the controller."""
        if self.type_id == 12:
            return str(value).encode("latin-1") + b"\x00"

        type_info = TYPE_MAP.get(self.type_id)
        if not type_info:
            raise ValueError(f"Unknown type {self.type_id}")

        _, fmt, _ = type_info
        if self.exponent != 0:
            value = int(value / (10 ** self.exponent))
        return struct.pack(fmt, value)
