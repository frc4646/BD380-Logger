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
    interval: float = typer.Option(1.0, "--interval", "-i", help="Poll interval in seconds."),
    current: float = typer.Option(None, "--current", "-c", help="Start discharge at this current (A)."),
    cutoff: float = typer.Option(10.5, "--cutoff", help="Cutoff voltage (V)."),
) -> None:
    """Connect to a BD380 and record samples until Ctrl-C.

    If --current is specified, starts a discharge automatically.
    Otherwise just monitors (you can start manually on the device or use 'bd380 start').
    """

    async def _run() -> None:
        typer.echo(f"Connecting to {address}...")
        async with BD380(address) as dev:
            typer.echo("Initializing device...")
            await dev.init()

            # Start discharge if requested
            if current is not None:
                typer.echo(f"Starting discharge: {current}A, cutoff {cutoff}V...")
                if await dev.start_discharge(current_A=current, cutoff_V=cutoff):
                    typer.echo("Discharge started.")
                else:
                    typer.echo("Warning: No ack from device, discharge may not have started.")

            async with Recorder(out) as rec:
                typer.echo(f"Recording to {rec.jsonl_path} (+ {rec.csv_path.name}). Ctrl-C to stop.\n")
                count = 0
                try:
                    async for sample in dev.poll_stream(interval=interval):
                        rec.write(sample)
                        count += 1
                        # Print live status
                        state_str = "DISCH" if sample.state == 1 else "IDLE "
                        typer.echo(
                            f"\r[{sample.t:6.1f}s] {state_str} "
                            f"V={sample.voltage_mV/1000:.3f}V "
                            f"I={sample.current_mA:4d}mA "
                            f"cap={sample.capacity_mAh:5d}mAh "
                            f"T={sample.temp_C}°C",
                            nl=False,
                        )
                except asyncio.CancelledError:
                    pass
                typer.echo(f"\n\nWrote {count} samples.")

    try:
        asyncio.run(_run())
    except KeyboardInterrupt:
        typer.echo("\nStopped.")


@app.command("start")
def start_cmd(
    address: str = typer.Option(..., "--address", "-a", help="BLE address/UUID."),
    current: float = typer.Option(1.5, "--current", "-c", help="Discharge current (A)."),
    cutoff: float = typer.Option(10.5, "--cutoff", help="Cutoff voltage (V)."),
) -> None:
    """Start a discharge on the BD380."""

    async def _run() -> None:
        typer.echo(f"Connecting to {address}...")
        async with BD380(address) as dev:
            typer.echo("Initializing device...")
            await dev.init()
            typer.echo(f"Starting discharge: {current}A, cutoff {cutoff}V...")
            if await dev.start_discharge(current_A=current, cutoff_V=cutoff):
                typer.echo("Discharge started successfully.")
            else:
                typer.echo("Failed to start discharge (no ack).", err=True)
                raise typer.Exit(1)

    asyncio.run(_run())


@app.command("stop")
def stop_cmd(
    address: str = typer.Option(..., "--address", "-a", help="BLE address/UUID."),
) -> None:
    """Stop the current discharge on the BD380."""

    async def _run() -> None:
        typer.echo(f"Connecting to {address}...")
        async with BD380(address) as dev:
            typer.echo("Sending stop command...")
            if await dev.stop_discharge():
                typer.echo("Discharge stopped.")
            else:
                typer.echo("Failed to stop discharge (no ack).", err=True)
                raise typer.Exit(1)

    asyncio.run(_run())


if __name__ == "__main__":
    app()
