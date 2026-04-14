"""bd380 CLI."""

from __future__ import annotations

import asyncio
from pathlib import Path

import typer

from .device import BD380
from .recorder import Recorder
from .transport import SERVICE_UUID, scan

app = typer.Typer(add_completion=False, help="Data logger for the SkyRC BD380.")


@app.command("scan")
def scan_cmd(
    timeout: float = typer.Option(5.0, help="Scan duration in seconds."),
    all_devices: bool = typer.Option(
        False, "--all", help="Show every device, not just likely BD380s."
    ),
) -> None:
    """List nearby BLE devices. By default filters to likely BD380 candidates."""

    async def _run() -> None:
        results = await scan(timeout=timeout)
        if not results:
            typer.echo("No devices seen.")
            return
        for d in results:
            likely = SERVICE_UUID in [u.lower() for u in d.service_uuids] or (
                d.name and any(s in d.name.lower() for s in ("skyrc", "bd380", "charger"))
            )
            if not all_devices and not likely:
                continue
            marker = "*" if likely else " "
            name = d.name or "?"
            rssi = f"{d.rssi:>4} dBm" if d.rssi is not None else "   ?    "
            typer.echo(f"{marker} {d.address}  {rssi}  {name}")

    asyncio.run(_run())


@app.command("log")
def log_cmd(
    address: str = typer.Option(..., "--address", "-a", help="BLE address/UUID."),
    out: Path = typer.Option(Path("session.jsonl"), "--out", "-o", help="Output path."),
) -> None:
    """Connect to a BD380 and record samples until Ctrl-C."""

    async def _run() -> None:
        typer.echo(f"Connecting to {address}...")
        async with BD380(address) as dev, Recorder(out) as rec:
            typer.echo(f"Recording to {rec.jsonl_path} (+ {rec.csv_path.name}). Ctrl-C to stop.")
            count = 0
            try:
                async for sample in dev.stream():
                    rec.write(sample)
                    count += 1
                    if count % 10 == 0:
                        typer.echo(f"  {count} samples...")
            except asyncio.CancelledError:
                pass
            typer.echo(f"Wrote {count} samples.")

    try:
        asyncio.run(_run())
    except KeyboardInterrupt:
        typer.echo("\nStopped.")


if __name__ == "__main__":
    app()
