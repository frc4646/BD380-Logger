"""High-level BD380 device API.

Built on top of ``transport`` (BLE I/O) and ``protocol`` (frame codec).
Consumers get an async iterator of ``Sample`` objects; they don't touch
Bleak or byte layouts.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator

from .protocol import Frame, ProtocolError, Sample, decode_sample
from .transport import Transport


class BD380:
    def __init__(self, address: str):
        self.address = address
        self._transport: Transport | None = None
        self._queue: asyncio.Queue[Sample] = asyncio.Queue()
        self._t0: float = 0.0

    async def __aenter__(self) -> "BD380":
        self._transport = Transport(self.address)
        await self._transport.__aenter__()
        self._t0 = time.monotonic()
        await self._transport.subscribe(self._on_notify)
        return self

    async def __aexit__(self, *exc) -> None:
        if self._transport is not None:
            try:
                await self._transport.unsubscribe()
            except Exception:
                pass
            await self._transport.__aexit__(*exc)
            self._transport = None

    def _on_notify(self, data: bytes) -> None:
        t = time.monotonic() - self._t0
        try:
            frame = Frame.parse(data, strict=False)
        except ProtocolError:
            # During reverse engineering we still want to see bad frames.
            # Park a raw-only Sample so nothing is silently dropped.
            self._queue.put_nowait(Sample(t=t, raw_hex=data.hex()))
            return
        self._queue.put_nowait(decode_sample(frame, t))

    async def stream(self) -> AsyncIterator[Sample]:
        """Yield decoded samples as they arrive. Cancel the task to stop."""
        while True:
            yield await self._queue.get()
