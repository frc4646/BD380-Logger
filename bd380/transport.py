"""BLE transport for the BD380.

Thin async wrapper over Bleak. Knows how to connect by address, subscribe to
notifications on a characteristic, and write frames. It does not know about
framing — that's ``protocol.py`` — or about semantics — that's ``device.py``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from bleak import BleakClient, BleakScanner
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData

# SkyRC-family serial-port-emulation UUIDs. Our working hypothesis is that the
# BD380 uses these too; probe.py confirms (or refutes) this.
SERVICE_UUID = "0000ffe0-0000-1000-8000-00805f9b34fb"
CHAR_UUID = "0000ffe1-0000-1000-8000-00805f9b34fb"

NotifyHandler = Callable[[bytes], Awaitable[None] | None]


@dataclass
class Discovered:
    address: str
    name: str | None
    rssi: int | None
    service_uuids: list[str]


async def scan(timeout: float = 5.0) -> list[Discovered]:
    """Passive scan. Returns every advertising device seen during ``timeout``."""
    results: dict[str, Discovered] = {}

    def _cb(dev: BLEDevice, adv: AdvertisementData) -> None:
        results[dev.address] = Discovered(
            address=dev.address,
            name=adv.local_name or dev.name,
            rssi=adv.rssi,
            service_uuids=list(adv.service_uuids or []),
        )

    scanner = BleakScanner(detection_callback=_cb)
    await scanner.start()
    try:
        await asyncio.sleep(timeout)
    finally:
        await scanner.stop()
    return list(results.values())


class Transport:
    """Connected BLE session. Use as an async context manager."""

    def __init__(self, address: str, char_uuid: str = CHAR_UUID):
        self.address = address
        self.char_uuid = char_uuid
        self._client: BleakClient | None = None

    async def __aenter__(self) -> "Transport":
        self._client = BleakClient(self.address)
        await self._client.connect()
        return self

    async def __aexit__(self, *exc) -> None:
        if self._client is not None:
            try:
                await self._client.disconnect()
            finally:
                self._client = None

    @property
    def client(self) -> BleakClient:
        if self._client is None:
            raise RuntimeError("Transport not connected")
        return self._client

    async def list_characteristics(self) -> list[tuple[str, str, list[str]]]:
        """(service_uuid, char_uuid, properties) for every characteristic."""
        out: list[tuple[str, str, list[str]]] = []
        for service in self.client.services:
            for char in service.characteristics:
                out.append((service.uuid, char.uuid, list(char.properties)))
        return out

    async def subscribe(self, handler: NotifyHandler, char_uuid: str | None = None) -> None:
        uuid = char_uuid or self.char_uuid

        async def _wrap(_sender, data: bytearray) -> None:
            result = handler(bytes(data))
            if asyncio.iscoroutine(result):
                await result

        await self.client.start_notify(uuid, _wrap)

    async def unsubscribe(self, char_uuid: str | None = None) -> None:
        await self.client.stop_notify(char_uuid or self.char_uuid)

    async def write(self, data: bytes, char_uuid: str | None = None, *, response: bool = False) -> None:
        await self.client.write_gatt_char(char_uuid or self.char_uuid, data, response=response)
