"""bd380 CLI."""

from __future__ import annotations

import asyncio
from dataclasses import asdict
from pathlib import Path

import typer

from .device import BD380
from .power import no_sleep
from .recorder import Recorder
from .transport import SERVICE_UUID, scan

app = typer.Typer(add_completion=False, help="Data logger for the SkyRC BD380.")

# Battery subcommand group
battery_app = typer.Typer(help="Manage batteries in the tracking database.")
app.add_typer(battery_app, name="battery")

# Session subcommand group
session_app = typer.Typer(help="View and manage discharge sessions.")
app.add_typer(session_app, name="session")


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
    timeout: int = typer.Option(14400, "--timeout", "-t", help="Discharge timeout in seconds (default 14400 = 4h)."),
    battery: str = typer.Option(None, "--battery", "-b", help="Battery ID or label to associate."),
    no_db: bool = typer.Option(False, "--no-db", help="Disable database recording."),
) -> None:
    """Connect to a BD380 and record samples until Ctrl-C.

    If --current is specified, starts a discharge automatically.
    Otherwise just monitors (you can start manually on the device or use 'bd380 start').

    If --battery is specified, resolves the ID/label and associates
    the session with that battery in the database.
    """
    # Resolve battery if specified
    battery_id: str | None = None
    if battery is not None:
        from . import db

        with db.connect() as conn:
            bat = db.resolve_battery(conn, battery)
            if bat is None:
                typer.echo(f"Error: Battery '{battery}' not found.", err=True)
                typer.echo("Hint: Use 'bd380 battery list' to see available batteries.", err=True)
                typer.echo("Hint: Use 'bd380 battery add --label <name>' to create one.", err=True)
                raise typer.Exit(1)
            battery_id = bat.id
            typer.echo(f"Recording for battery: {bat.label} ({bat.id[:8]}...)")

    async def _run() -> None:
        count = 0
        consecutive_errors = 0
        max_errors = 5
        reconnect_delay = 2.0
        started_discharge = False

        async with Recorder(
            out,
            battery_id=battery_id,
            device_address=address,
            cutoff_V=cutoff,
            current_A=current,
            db_path=False if no_db else None,
        ) as rec:
            typer.echo(f"Recording to {rec.jsonl_path} (+ {rec.csv_path.name}). Ctrl-C to stop.\n")

            while True:  # Reconnection loop
                try:
                    typer.echo(f"Connecting to {address}...")
                    async with BD380(address) as dev:
                        typer.echo("Initializing device...")
                        await dev.init()
                        consecutive_errors = 0

                        # Start discharge only on first connection if requested
                        if current is not None and not started_discharge:
                            timeout_str = f"{timeout//3600}h{(timeout%3600)//60}m" if timeout >= 3600 else f"{timeout}s"
                            typer.echo(f"Starting discharge: {current}A, cutoff {cutoff}V, timeout {timeout_str}...")
                            if await dev.start_discharge(current_A=current, cutoff_V=cutoff, timeout_s=timeout):
                                typer.echo("Discharge started.")
                                started_discharge = True
                            else:
                                typer.echo("Warning: No ack from device, discharge may not have started.")

                        # Poll loop
                        try:
                            async for sample in dev.poll_stream(interval=interval):
                                rec.write(sample)
                                count += 1
                                consecutive_errors = 0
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
                            raise
                        except Exception as e:
                            consecutive_errors += 1
                            typer.echo(f"\nPoll error: {e}")

                except asyncio.CancelledError:
                    break
                except Exception as e:
                    consecutive_errors += 1
                    typer.echo(f"\nConnection error: {e}")

                # Check if we should try to reconnect
                if consecutive_errors >= max_errors:
                    typer.echo(f"\nToo many errors ({max_errors}), giving up.")
                    break

                typer.echo(f"\nReconnecting in {reconnect_delay}s... (attempt {consecutive_errors}/{max_errors})")
                await asyncio.sleep(reconnect_delay)

            typer.echo(f"\n\nWrote {count} samples.")

    with no_sleep() as sleep_prevented:
        if sleep_prevented:
            typer.echo("Sleep prevention active.")
        try:
            asyncio.run(_run())
        except KeyboardInterrupt:
            typer.echo("\nStopped.")


@app.command("start")
def start_cmd(
    address: str = typer.Option(..., "--address", "-a", help="BLE address/UUID."),
    current: float = typer.Option(1.5, "--current", "-c", help="Discharge current (A)."),
    cutoff: float = typer.Option(10.5, "--cutoff", help="Cutoff voltage (V)."),
    timeout: int = typer.Option(14400, "--timeout", "-t", help="Discharge timeout in seconds (default 14400 = 4h)."),
) -> None:
    """Start a discharge on the BD380."""

    async def _run() -> None:
        typer.echo(f"Connecting to {address}...")
        async with BD380(address) as dev:
            typer.echo("Initializing device...")
            await dev.init()
            timeout_str = f"{timeout//3600}h{(timeout%3600)//60}m" if timeout >= 3600 else f"{timeout}s"
            typer.echo(f"Starting discharge: {current}A, cutoff {cutoff}V, timeout {timeout_str}...")
            if await dev.start_discharge(current_A=current, cutoff_V=cutoff, timeout_s=timeout):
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


# --- Battery subcommands ---


@battery_app.command("add")
def battery_add(
    label: str = typer.Option(..., "--label", "-l", help="Human-readable battery name."),
    manufacturer: str = typer.Option(None, "--manufacturer", "-m", help="Battery manufacturer."),
    model: str = typer.Option(None, "--model", help="Battery model number."),
    nominal_Ah: float = typer.Option(None, "--nominal-Ah", help="Nominal capacity in Ah."),
    purchased_on: str = typer.Option(None, "--purchased", help="Purchase date (YYYY-MM-DD)."),
    notes: str = typer.Option(None, "--notes", "-n", help="Additional notes."),
) -> None:
    """Add a new battery to the database."""
    from . import db

    with db.connect() as conn:
        # Check for duplicate label
        existing = db.get_battery_by_label(conn, label)
        if existing is not None:
            typer.echo(f"Error: Battery with label '{label}' already exists.", err=True)
            raise typer.Exit(1)

        battery_id = db.create_battery(
            conn,
            label=label,
            manufacturer=manufacturer,
            model=model,
            nominal_Ah=nominal_Ah,
            purchased_on=purchased_on,
            notes=notes,
        )
        conn.commit()

    typer.echo(f"Created battery '{label}' with ID: {battery_id}")


@battery_app.command("list")
def battery_list(
    all_batteries: bool = typer.Option(False, "--all", "-a", help="Include retired batteries."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON."),
) -> None:
    """List all batteries in the database."""
    import json

    from . import db

    with db.connect() as conn:
        batteries = db.list_batteries(conn, include_retired=all_batteries)

        if not batteries:
            typer.echo("No batteries found. Use 'bd380 battery add' to create one.")
            return

        if json_output:
            typer.echo(json.dumps([asdict(b) for b in batteries], indent=2))
            return

        # Table output
        typer.echo(f"{'Label':<12} {'ID':<10} {'Nominal':<8} {'Last Test':<12} {'mAh':<6} {'Status'}")
        typer.echo("-" * 70)
        for bat in batteries:
            # Get latest discharge session for this battery
            latest = db.get_latest_session_for_battery(conn, bat.id)
            last_test = latest.started_at[:10] if latest and latest.started_at else "-"
            last_mah = str(latest.delivered_mAh) if latest and latest.delivered_mAh else "-"
            status = "RETIRED" if bat.is_retired else "Active"
            nominal = f"{bat.nominal_Ah:.0f}Ah" if bat.nominal_Ah else "-"

            typer.echo(
                f"{bat.label:<12} {bat.id[:8]+'...':<10} {nominal:<8} "
                f"{last_test:<12} {last_mah:<6} {status}"
            )


@battery_app.command("show")
def battery_show(
    id_or_label: str = typer.Argument(..., help="Battery ID or label."),
    limit: int = typer.Option(10, "--limit", "-n", help="Max sessions to show."),
) -> None:
    """Show details and discharge history for a battery."""
    from . import db

    with db.connect() as conn:
        bat = db.resolve_battery(conn, id_or_label)
        if bat is None:
            typer.echo(f"Error: Battery '{id_or_label}' not found.", err=True)
            raise typer.Exit(1)

        # Battery info
        typer.echo(f"Battery: {bat.label}")
        typer.echo(f"ID: {bat.id}")
        if bat.manufacturer:
            typer.echo(f"Manufacturer: {bat.manufacturer}")
        if bat.model:
            typer.echo(f"Model: {bat.model}")
        if bat.nominal_Ah:
            typer.echo(f"Nominal capacity: {bat.nominal_Ah} Ah")
        if bat.purchased_on:
            typer.echo(f"Purchased: {bat.purchased_on}")
        if bat.retired_on:
            typer.echo(f"Retired: {bat.retired_on}")
        if bat.notes:
            typer.echo(f"Notes: {bat.notes}")

        # Discharge history
        sessions = db.list_sessions_for_battery(conn, bat.id, limit=limit)
        if not sessions:
            typer.echo("\nNo discharge sessions recorded.")
            return

        typer.echo(f"\nDischarge History (last {len(sessions)} sessions):")
        typer.echo(f"{'Date':<12} {'Duration':<10} {'mAh':<6} {'mWh':<6} {'mOhm':<6} {'Status'}")
        typer.echo("-" * 60)
        for sess in sessions:
            date = sess.started_at[:10] if sess.started_at else "-"
            dur = f"{sess.duration_s // 60}m" if sess.duration_s else "-"
            mah = str(sess.delivered_mAh) if sess.delivered_mAh else "-"
            mwh = str(sess.delivered_mWh) if sess.delivered_mWh else "-"
            mohm = str(sess.final_mOhm) if sess.final_mOhm else "-"
            typer.echo(f"{date:<12} {dur:<10} {mah:<6} {mwh:<6} {mohm:<6} {sess.status}")


@battery_app.command("edit")
def battery_edit(
    id_or_label: str = typer.Argument(..., help="Battery ID or label."),
    label: str = typer.Option(None, "--label", "-l", help="New label."),
    manufacturer: str = typer.Option(None, "--manufacturer", "-m", help="New manufacturer."),
    model: str = typer.Option(None, "--model", help="New model."),
    nominal_Ah: float = typer.Option(None, "--nominal-Ah", help="New nominal capacity."),
    notes: str = typer.Option(None, "--notes", "-n", help="New notes."),
) -> None:
    """Edit a battery's details."""
    from . import db

    with db.connect() as conn:
        bat = db.resolve_battery(conn, id_or_label)
        if bat is None:
            typer.echo(f"Error: Battery '{id_or_label}' not found.", err=True)
            raise typer.Exit(1)

        # Build updates dict with only provided values
        updates = {}
        if label is not None:
            # Check for duplicate label
            existing = db.get_battery_by_label(conn, label)
            if existing and existing.id != bat.id:
                typer.echo(f"Error: Battery with label '{label}' already exists.", err=True)
                raise typer.Exit(1)
            updates["label"] = label
        if manufacturer is not None:
            updates["manufacturer"] = manufacturer
        if model is not None:
            updates["model"] = model
        if nominal_Ah is not None:
            updates["nominal_Ah"] = nominal_Ah
        if notes is not None:
            updates["notes"] = notes

        if not updates:
            typer.echo("No changes specified. Use --label, --manufacturer, --model, --nominal-Ah, or --notes.")
            return

        db.update_battery(conn, bat.id, **updates)
        conn.commit()
        typer.echo(f"Updated battery '{bat.label}'.")


@battery_app.command("retire")
def battery_retire(
    id_or_label: str = typer.Argument(..., help="Battery ID or label."),
    force: bool = typer.Option(False, "--force", "-f", help="Skip confirmation."),
) -> None:
    """Mark a battery as retired."""
    from . import db

    with db.connect() as conn:
        bat = db.resolve_battery(conn, id_or_label)
        if bat is None:
            typer.echo(f"Error: Battery '{id_or_label}' not found.", err=True)
            raise typer.Exit(1)

        if bat.is_retired:
            typer.echo(f"Battery '{bat.label}' is already retired.")
            return

        if not force:
            confirm = typer.confirm(f"Retire battery '{bat.label}'?")
            if not confirm:
                typer.echo("Cancelled.")
                return

        db.retire_battery(conn, bat.id)
        conn.commit()
        typer.echo(f"Battery '{bat.label}' marked as retired.")


# --- Session subcommands ---


@session_app.command("list")
def session_list(
    limit: int = typer.Option(20, "--limit", "-n", help="Max sessions to show."),
    all_sessions: bool = typer.Option(False, "--all", "-a", help="Include sessions without a battery."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON."),
) -> None:
    """List recent discharge sessions."""
    import json

    from . import db

    with db.connect() as conn:
        sessions = db.list_all_sessions(conn, limit=limit, include_unassociated=all_sessions)

        if not sessions:
            typer.echo("No sessions found.")
            return

        if json_output:
            typer.echo(json.dumps([asdict(s) for s in sessions], indent=2))
            return

        # Build battery lookup for labels
        batteries = {b.id: b for b in db.list_batteries(conn, include_retired=True)}

        typer.echo(f"{'ID':<10} {'Date':<12} {'Battery':<12} {'mAh':<6} {'Duration':<10} {'Status'}")
        typer.echo("-" * 70)
        for sess in sessions:
            sess_id = sess.id[:8] + "..."
            date = sess.started_at[:10] if sess.started_at else "-"
            battery_label = "-"
            if sess.battery_id and sess.battery_id in batteries:
                battery_label = batteries[sess.battery_id].label
            mah = str(sess.delivered_mAh) if sess.delivered_mAh else "-"
            dur = f"{sess.duration_s // 60}m" if sess.duration_s else "-"
            typer.echo(f"{sess_id:<10} {date:<12} {battery_label:<12} {mah:<6} {dur:<10} {sess.status}")


@session_app.command("show")
def session_show(
    session_id: str = typer.Argument(..., help="Session ID (full or prefix)."),
) -> None:
    """Show details of a discharge session."""
    from . import db

    with db.connect() as conn:
        # Try exact match first, then prefix match
        sess = db.get_discharge_session(conn, session_id)
        if not sess:
            # Try prefix match
            rows = conn.execute(
                "SELECT * FROM discharge_session WHERE id LIKE ? LIMIT 2",
                (session_id + "%",),
            ).fetchall()
            if len(rows) == 1:
                sess = db.DischargeSession.from_row(rows[0])
            elif len(rows) > 1:
                typer.echo(f"Error: Multiple sessions match prefix '{session_id}'.", err=True)
                raise typer.Exit(1)

        if not sess:
            typer.echo(f"Error: Session '{session_id}' not found.", err=True)
            raise typer.Exit(1)

        typer.echo(f"Session: {sess.id}")
        typer.echo(f"Status: {sess.status}")
        typer.echo(f"Started: {sess.started_at}")
        if sess.ended_at:
            typer.echo(f"Ended: {sess.ended_at}")

        if sess.battery_id:
            bat = db.get_battery_by_id(conn, sess.battery_id)
            if bat:
                typer.echo(f"Battery: {bat.label} ({bat.id})")
            else:
                typer.echo(f"Battery ID: {sess.battery_id}")

        if sess.device_address:
            typer.echo(f"Device: {sess.device_address}")
        if sess.current_A:
            typer.echo(f"Current: {sess.current_A} A")
        if sess.cutoff_V:
            typer.echo(f"Cutoff: {sess.cutoff_V} V")

        typer.echo("")
        typer.echo("Results:")
        if sess.delivered_mAh:
            typer.echo(f"  Capacity: {sess.delivered_mAh} mAh")
        if sess.delivered_mWh:
            typer.echo(f"  Energy: {sess.delivered_mWh} mWh")
        if sess.final_voltage_mV:
            typer.echo(f"  Final voltage: {sess.final_voltage_mV / 1000:.3f} V")
        if sess.final_mOhm:
            typer.echo(f"  Internal resistance: {sess.final_mOhm} mΩ")
        if sess.duration_s:
            typer.echo(f"  Duration: {sess.duration_s // 60}m {sess.duration_s % 60}s")
        if sess.sample_count:
            typer.echo(f"  Samples: {sess.sample_count}")
        if sess.log_path:
            typer.echo(f"  Log file: {sess.log_path}")


@session_app.command("delete")
def session_delete(
    session_id: str = typer.Argument(..., help="Session ID (full or prefix)."),
    force: bool = typer.Option(False, "--force", "-f", help="Skip confirmation."),
) -> None:
    """Delete a discharge session."""
    from . import db
    from .models import DischargeSession

    with db.connect() as conn:
        # Try exact match first, then prefix match
        sess = db.get_discharge_session(conn, session_id)
        if not sess:
            # Try prefix match
            rows = conn.execute(
                "SELECT * FROM discharge_session WHERE id LIKE ? LIMIT 2",
                (session_id + "%",),
            ).fetchall()
            if len(rows) == 1:
                sess = DischargeSession.from_row(rows[0])
            elif len(rows) > 1:
                typer.echo(f"Error: Multiple sessions match prefix '{session_id}'.", err=True)
                raise typer.Exit(1)

        if not sess:
            typer.echo(f"Error: Session '{session_id}' not found.", err=True)
            raise typer.Exit(1)

        # Show what we're deleting
        date = sess.started_at[:10] if sess.started_at else "?"
        mah = f"{sess.delivered_mAh} mAh" if sess.delivered_mAh else "no data"
        typer.echo(f"Session: {sess.id}")
        typer.echo(f"Date: {date}, {mah}")

        if not force:
            confirm = typer.confirm("Delete this session?")
            if not confirm:
                typer.echo("Cancelled.")
                return

        db.delete_discharge_session(conn, sess.id)
        conn.commit()
        typer.echo("Session deleted.")


if __name__ == "__main__":
    app()
