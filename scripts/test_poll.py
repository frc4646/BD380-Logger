"""Quick test script to verify BD380 polling works.

Usage:
    python scripts/test_poll.py --address <UUID>
    python scripts/test_poll.py --scan
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

# Add repo root to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bd380.device import BD380
from bd380.transport import scan


async def do_scan() -> None:
    print("Scanning for BLE devices...")
    results = await scan(timeout=5.0)
    for d in results:
        name = d.name or "?"
        rssi = f"{d.rssi:>4} dBm" if d.rssi is not None else "   ?    "
        print(f"{d.address}  {rssi}  {name}")


async def do_poll(address: str, count: int) -> None:
    print(f"Connecting to {address}...")
    async with BD380(address) as dev:
        print("Connected. Sending init sequence...")
        await dev.init()
        print("Init complete. Starting poll loop...\n")

        i = 0
        async for sample in dev.poll_stream(interval=1.0):
            print(
                f"[{sample.t:6.1f}s] "
                f"state={sample.state} "
                f"V={sample.voltage_mV/1000:.3f}V "
                f"I={sample.current_mA}mA "
                f"cap={sample.capacity_mAh}mAh "
                f"E={sample.energy_mWh}mWh "
                f"T={sample.temp_C}°C "
                f"t_elapsed={sample.elapsed_s}s"
            )
            i += 1
            if count > 0 and i >= count:
                break


def main() -> None:
    p = argparse.ArgumentParser(description="Test BD380 polling")
    p.add_argument("--scan", action="store_true", help="Scan and exit")
    p.add_argument("--address", "-a", help="BLE address/UUID")
    p.add_argument("--count", "-n", type=int, default=10, help="Number of polls (0=forever)")
    args = p.parse_args()

    try:
        if args.scan:
            asyncio.run(do_scan())
        elif args.address:
            asyncio.run(do_poll(args.address, args.count))
        else:
            p.error("pass --scan or --address")
    except KeyboardInterrupt:
        print("\nInterrupted")


if __name__ == "__main__":
    main()
