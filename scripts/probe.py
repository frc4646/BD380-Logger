"""Phase A BLE probe: connect to a BD380 and dump everything it notifies.

Enumerates GATT services/characteristics, subscribes to every notifiable
characteristic, and logs raw hex with timestamps. Goal is to discover the
actual service/characteristic UUIDs and any periodic frame shape.

Usage:
    python scripts/probe.py --address <UUID> --out captures/probe.log
    python scripts/probe.py --scan
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from pathlib import Path

from bleak import BleakClient

# Add repo root to sys.path so `from bd380...` works when invoked directly.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bd380.transport import scan  # noqa: E402


async def do_scan(timeout: float) -> None:
    results = await scan(timeout=timeout)
    if not results:
        print("No BLE devices seen.")
        return
    for d in results:
        name = d.name or "?"
        rssi = f"{d.rssi:>4} dBm" if d.rssi is not None else "   ?    "
        services = ", ".join(d.service_uuids) if d.service_uuids else "-"
        print(f"{d.address}  {rssi}  {name}")
        print(f"    services: {services}")


async def do_probe(address: str, out: Path, duration: float) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    log = out.open("w", encoding="utf-8")

    def emit(line: str) -> None:
        print(line)
        log.write(line + "\n")
        log.flush()

    emit(f"# probe {address}  duration={duration}s  t0={time.time()}")

    async with BleakClient(address) as client:
        emit(f"# connected, mtu={client.mtu_size}")
        notifiable: list[str] = []
        for svc in client.services:
            emit(f"service {svc.uuid}")
            for ch in svc.characteristics:
                props = ",".join(ch.properties)
                emit(f"  char {ch.uuid}  [{props}]")
                if "notify" in ch.properties or "indicate" in ch.properties:
                    notifiable.append(ch.uuid)

        emit(f"# subscribing to {len(notifiable)} characteristic(s)")
        t0 = time.monotonic()

        def make_handler(uuid: str):
            def _h(_sender, data: bytearray) -> None:
                t = time.monotonic() - t0
                emit(f"{t:8.3f}  {uuid}  {bytes(data).hex()}")

            return _h

        for uuid in notifiable:
            try:
                await client.start_notify(uuid, make_handler(uuid))
            except Exception as e:
                emit(f"# start_notify failed on {uuid}: {e}")

        emit(f"# listening for {duration}s (Ctrl-C to stop early)")
        try:
            await asyncio.sleep(duration)
        except asyncio.CancelledError:
            pass
        finally:
            for uuid in notifiable:
                try:
                    await client.stop_notify(uuid)
                except Exception:
                    pass

    log.close()
    print(f"# wrote {out}")


def main() -> None:
    p = argparse.ArgumentParser(description="BD380 BLE probe")
    p.add_argument("--scan", action="store_true", help="Scan and exit.")
    p.add_argument("--address", "-a", help="BLE address/UUID to connect to.")
    p.add_argument("--out", "-o", default="captures/probe.log", type=Path)
    p.add_argument("--duration", "-d", default=120.0, type=float, help="Seconds to listen.")
    p.add_argument("--scan-timeout", default=5.0, type=float)
    args = p.parse_args()

    try:
        if args.scan:
            asyncio.run(do_scan(args.scan_timeout))
        elif args.address:
            asyncio.run(do_probe(args.address, args.out, args.duration))
        else:
            p.error("pass --scan or --address")
    except KeyboardInterrupt:
        print("\n# interrupted")


if __name__ == "__main__":
    main()
