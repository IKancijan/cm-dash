"""GM3 serial transport — RS-485 communication via USB adapter."""

import asyncio
import logging
import struct
from typing import Optional

import serial_asyncio

from .const import FRAME_START, FRAME_STOP
from .protocol import GM3Frame, compute_crc16

logger = logging.getLogger(__name__)


class GM3SerialTransport:
    """Async serial transport for GM3 protocol over RS-485.

    Manages the serial connection and provides frame-level send/receive
    with a sliding buffer parser that handles partial reads and frame sync.
    """

    def __init__(self, port: str, baudrate: int = 115200):
        self.port = port
        self.baudrate = baudrate
        self._reader: Optional[asyncio.StreamReader] = None
        self._writer: Optional[asyncio.StreamWriter] = None
        self._buffer = bytearray()

    async def connect(self) -> None:
        """Open the serial port."""
        self._reader, self._writer = await serial_asyncio.open_serial_connection(
            url=self.port,
            baudrate=self.baudrate,
            bytesize=8,
            parity="N",
            stopbits=1,
        )
        self._buffer.clear()
        logger.info("Serial connected: %s @ %d", self.port, self.baudrate)

    async def close(self) -> None:
        """Close the serial port."""
        if self._writer:
            self._writer.close()
            self._writer = None
            self._reader = None
        self._buffer.clear()
        logger.info("Serial disconnected")

    async def send_frame(self, frame: GM3Frame) -> None:
        """Serialize and send a GM3 frame."""
        raw = frame.to_bytes()
        self._writer.write(raw)
        await self._writer.drain()
        logger.debug("TX [%d bytes] cmd=0x%02X dest=%d", len(raw), frame.cmd, frame.dest)

    async def read_frame(self, timeout: float = 5.0) -> Optional[GM3Frame]:
        """Read and parse the next valid GM3 frame from the serial buffer.

        Uses a sliding window to find FRAME_START, then reads enough bytes
        to complete the frame. Returns None on timeout.
        """
        deadline = asyncio.get_event_loop().time() + timeout

        while True:
            remaining = deadline - asyncio.get_event_loop().time()
            if remaining <= 0:
                return None

            # Try to parse a frame from the buffer
            frame = self._try_parse_buffer()
            if frame is not None:
                return frame

            # Read more data
            try:
                chunk = await asyncio.wait_for(
                    self._reader.read(256),
                    timeout=min(remaining, 1.0),
                )
                if chunk:
                    self._buffer.extend(chunk)
            except asyncio.TimeoutError:
                continue

    def _try_parse_buffer(self) -> Optional[GM3Frame]:
        """Try to extract a complete, valid frame from the buffer."""
        while True:
            # Find start byte
            start_idx = self._buffer.find(FRAME_START)
            if start_idx == -1:
                self._buffer.clear()
                return None
            if start_idx > 0:
                # Discard bytes before start
                del self._buffer[:start_idx]

            # Need at least: start(1) + len(2) + min_body(5) + crc(2) + stop(1) = 11
            if len(self._buffer) < 8:
                return None

            # Read length
            length = struct.unpack("<H", self._buffer[1:3])[0]
            if length < 5 or length > 1000:
                # Invalid length, skip this start byte
                del self._buffer[0]
                continue

            total = length + 6  # start + len(2) + body + crc(2) + stop

            if len(self._buffer) < total:
                return None  # Need more data

            # Check stop byte
            if self._buffer[total - 1] != FRAME_STOP:
                del self._buffer[0]
                continue

            # Verify CRC
            body_with_len = bytes(self._buffer[1 : 3 + length])
            crc_received = struct.unpack(">H", self._buffer[3 + length : 5 + length])[0]
            crc_computed = compute_crc16(body_with_len)

            if crc_received != crc_computed:
                logger.debug(
                    "CRC mismatch: computed=0x%04X received=0x%04X",
                    crc_computed,
                    crc_received,
                )
                del self._buffer[0]
                continue

            # Valid frame — extract and consume
            raw = bytes(self._buffer[:total])
            del self._buffer[:total]

            frame = GM3Frame.from_bytes(raw)
            if frame:
                logger.debug(
                    "RX [%d bytes] cmd=0x%02X src=%d",
                    len(raw),
                    frame.cmd,
                    frame.src,
                )
            return frame
