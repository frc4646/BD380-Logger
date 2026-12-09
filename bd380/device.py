"""High-level BD380 device API.

Built on top of ``transport`` (BLE I/O) and ``protocol`` (frame codec).
Consumers get an async iterator of ``Sample`` objects; they don't touch
Bleak or byte layouts.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Callable
from typing import Any

from .protocol import (
    Frame,
    ProtocolError,
    Sample,
    decode_sample,
    encode_poll,
    encode_start_discharge,
    encode_stop,
)
from .transport import Transport


class BD380:
    """High-level BD380 interface.

    The BD380 uses a request/response model: the host sends a poll command
    (0x71) and the device responds with a status frame. The app polls every
    ~1 second.

    Usage::

        async with BD380(address) as dev:
            await dev.init()  # required before polling
            async for sample in dev.poll_stream():
                print(sample)
    """

    def __init__(self, address: str, transport_factory: Callable[[str], Any] | None = None):
        self.address = address
        self._transport_factory = transport_factory or Transport
        self._transport: Any = None
        self._response_queue: asyncio.Queue[bytes] = asyncio.Queue()
        self._t0: float = 0.0
        self._poll_task: asyncio.Task | None = None

    async def __aenter__(self) -> "BD380":
        transport = self._transport_factory(self.address)
        await transport.__aenter__()
        self._transport = transport
        self._t0 = time.monotonic()
        await self._transport.subscribe(self._on_notify)
        return self

    async def __aexit__(self, *exc) -> None:
        if self._poll_task is not None:
            self._poll_task.cancel()
            try:
                await self._poll_task
            except asyncio.CancelledError:
                pass
            self._poll_task = None
        if self._transport is not None:
            try:
                await self._transport.unsubscribe()
            except Exception:
                pass
            await self._transport.__aexit__(*exc)
            self._transport = None

    def _on_notify(self, data: bytes) -> None:
        """Queue raw notification bytes for processing."""
        self._response_queue.put_nowait(bytes(data))

    async def _send_and_wait(self, data: bytes, timeout: float = 2.0) -> bytes:
        """Send a command and wait for the response."""
        if self._transport is None:
            raise RuntimeError("Not connected")
        # Drain any stale responses
        while not self._response_queue.empty():
            try:
                self._response_queue.get_nowait()
            except asyncio.QueueEmpty:
                break
        await self._transport.write(data)
        return await asyncio.wait_for(self._response_queue.get(), timeout)

    async def init(self) -> None:
        """Send the initialization sequence required before polling works.

        The SkyCharger app sends: firmware query (0x57), unknown (0x65),
        settings (0x74), then starts polling (0x71). We replicate this.
        """
        if self._transport is None:
            raise RuntimeError("Not connected")
        # Init sequence from PacketLogger capture - exact bytes
        init_cmds = [
            # Firmware query (21 bytes)
            bytes.fromhex("0f1357010000000000000000000000000000000058"),
            # Unknown 0x65 (6 bytes)
            bytes.fromhex("0f0465000065"),
            # Settings (9 bytes)
            bytes.fromhex("0f0774000406040688"),
        ]
        for cmd in init_cmds:
            try:
                await self._send_and_wait(cmd, timeout=1.0)
            except asyncio.TimeoutError:
                # Some commands may not get responses, continue anyway
                pass
            await asyncio.sleep(0.1)

    async def poll(self) -> Sample:
        """Send a single poll command and return the decoded sample."""
        t = time.monotonic() - self._t0
        response = await self._send_and_wait(encode_poll(), timeout=2.0)
        try:
            frame = Frame.parse(response, strict=False)
        except ProtocolError:
            return Sample(t=t, raw_hex=response.hex())
        return decode_sample(frame, t)

    async def _send_and_wait_for_cmd(self, data: bytes, expected_cmd: int, timeout: float = 2.0) -> bytes | None:
        """Send a command and wait for a response with the expected command byte.

        This handles the case where responses may arrive out of order (e.g., a poll
        response arriving before a start ack).
        """
        if self._transport is None:
            raise RuntimeError("Not connected")
        await self._transport.write(data)

        deadline = asyncio.get_event_loop().time() + timeout
        while True:
            remaining = deadline - asyncio.get_event_loop().time()
            if remaining <= 0:
                return None
            try:
                response = await asyncio.wait_for(self._response_queue.get(), remaining)
                if len(response) >= 3 and response[2] == expected_cmd:
                    return response
                # Not the response we're looking for, put it back for poll() to handle
                # Actually, we can't easily put it back. Just discard non-matching responses.
            except asyncio.TimeoutError:
                return None

    async def start_discharge(
        self,
        current_A: float = 1.5,
        cutoff_V: float = 10.5,
        timeout_s: int = 14400,
    ) -> bool:
        """Start a discharge with the given settings.

        Args:
            current_A: Discharge current in amps (default 1.5A).
            cutoff_V: Cutoff voltage in volts (default 10.5V).
            timeout_s: Discharge timeout in seconds (default 14400 = 4 hours).

        Returns:
            True if the device acknowledged the command.
        """
        cmd = encode_start_discharge(current_A, cutoff_V, timeout_s)
        response = await self._send_and_wait_for_cmd(cmd, expected_cmd=0x70, timeout=2.0)
        return response is not None

    async def stop_discharge(self) -> bool:
        """Stop the current discharge.

        Returns:
            True if the device acknowledged the command.
        """
        cmd = encode_stop()
        response = await self._send_and_wait_for_cmd(cmd, expected_cmd=0xFE, timeout=2.0)
        return response is not None

    async def poll_stream(self, interval: float = 1.0) -> AsyncIterator[Sample]:
        """Continuously poll the device and yield samples.

        Args:
            interval: Seconds between polls (default 1.0, matching the app).
        """
        while True:
            try:
                sample = await self.poll()
                yield sample
            except asyncio.TimeoutError:
                # No response, skip this cycle
                pass
            await asyncio.sleep(interval)

    async def stream(self) -> AsyncIterator[Sample]:
        """Yield decoded samples as they arrive (legacy notification-based).

        Note: The BD380 requires polling - use poll_stream() instead.
        """
        while True:
            data = await self._response_queue.get()
            t = time.monotonic() - self._t0
            try:
                frame = Frame.parse(data, strict=False)
            except ProtocolError:
                yield Sample(t=t, raw_hex=data.hex())
                continue
            yield decode_sample(frame, t)
