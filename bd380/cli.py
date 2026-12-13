"""bd380 CLI."""

from __future__ import annotations

import asyncio
from dataclasses import asdict
from pathlib import Path

import typer

from .device import BD380
from .power import no_sleep
from .session import APP_CLOSED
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


MAX_TIMEOUT_S = 14400  # 4 h — the longest run we support


def _open_device(address: str | None, sim: bool, sim_speed: float = 60.0) -> BD380:
    """Build a BD380 for a real address, or the simulator."""
    if sim:
        from . import sim as simulator

        simulator.configure(simulator.SimConfig(speed=sim_speed))
        return BD380(simulator.SIM_ADDRESS, transport_factory=simulator.transport_factory)
    if not address:
        typer.echo("Error: --address is required (or use --sim).", err=True)
        raise typer.Exit(2)
    return BD380(address)


def _fmt_duration(seconds: int) -> str:
    if seconds >= 3600:
        return f"{seconds // 3600}h{(seconds % 3600) // 60:02d}m"
    return f"{seconds // 60}m" if seconds >= 60 else f"{seconds}s"


def _fmt_clock(seconds: int) -> str:
    return f"{seconds // 3600}:{(seconds % 3600) // 60:02d}:{seconds % 60:02d}"


@app.command("log")
def log_cmd(
    address: str = typer.Option(None, "--address", "-a", help="BLE address/UUID."),
    interval: float = typer.Option(1.0, "--interval", "-i", help="Poll interval in seconds."),
    current: float = typer.Option(None, "--current", "-c", help="Start discharge at this current (A)."),
    cutoff: float = typer.Option(10.5, "--cutoff", help="Cutoff voltage (V)."),
    timeout: int = typer.Option(
        MAX_TIMEOUT_S, "--timeout", "-t", min=60, max=MAX_TIMEOUT_S,
        help="Discharge timeout in seconds (max 14400 = 4h).",
    ),
    battery: str = typer.Option(None, "--battery", "-b", help="Battery ID or label to associate."),
    raw: Path = typer.Option(None, "--raw", help="Also write every raw sample to this JSONL file."),
    no_db: bool = typer.Option(False, "--no-db", help="Don't save to the database."),
    sim: bool = typer.Option(False, "--sim", help="Use the simulated BD380 instead of BLE."),
    sim_speed: float = typer.Option(60.0, "--sim-speed", help="Simulator time multiplier."),
) -> None:
    """Connect to a BD380 and record discharge sessions until Ctrl-C.

    If --current is given, starts a discharge. Otherwise it just monitors: start
    the discharge on the device (or with 'bd380 start') and it is picked up.
    Sessions are saved to the database as they happen.
    """
    from . import db
    from .recorder import RawLog
    from .session import END_REASON_LABELS, SessionEnded, SessionRecorder, SessionStarted

    dev_factory = lambda: _open_device(address, sim, sim_speed)  # noqa: E731
    device_address = dev_factory().address

    conn = db.open_db(":memory:" if no_db else None)
    recovered = db.recover_orphaned_sessions(conn)
    if recovered:
        typer.echo(f"Closed {len(recovered)} unfinished session(s) from a previous run.")

    battery_id: str | None = None
    if battery is not None:
        bat = db.resolve_battery(conn, battery)
        if bat is None:
            typer.echo(f"Error: Battery '{battery}' not found.", err=True)
            typer.echo("Hint: Use 'bd380 battery list' to see available batteries.", err=True)
            typer.echo("Hint: Use 'bd380 battery add --label <name>' to create one.", err=True)
            raise typer.Exit(1)
        battery_id = bat.id
        typer.echo(f"Recording for battery: {bat.label} ({bat.id[:8]}...)")

    recorder = SessionRecorder(
        conn,
        device_address=device_address,
        battery_id=battery_id,
        timeout_s=timeout,
        raw_log=RawLog(raw) if raw else None,
    )
    if raw:
        typer.echo(f"Raw samples -> {raw}")

    def _report(event) -> None:
        if isinstance(event, SessionStarted):
            verb = "Resumed" if event.resumed else "Started"
            typer.echo(f"\n{verb} session {event.session_id[:8]}...")
        elif isinstance(event, SessionEnded):
            s = event.session
            reason = END_REASON_LABELS.get(s.end_reason or "", s.end_reason)
            ah = (s.delivered_mAh or 0) / 1000
            typer.echo(
                f"\nSession {s.id[:8]}... ended: {reason}. "
                f"{ah:.3f} Ah, {_fmt_duration(s.duration_s or 0)}, {s.final_mOhm or '-'} mΩ"
            )

    async def _run() -> None:
        consecutive_errors = 0
        max_errors = 5
        reconnect_delay = 2.0
        started_discharge = False

        while True:  # Reconnection loop
            try:
                typer.echo(f"Connecting to {device_address}...")
                async with dev_factory() as dev:
                    typer.echo("Initializing device...")
                    await dev.init()
                    consecutive_errors = 0

                    if current is not None and not started_discharge:
                        typer.echo(
                            f"Starting discharge: {current}A, cutoff {cutoff}V, "
                            f"timeout {_fmt_duration(timeout)}..."
                        )
                        recorder.request_start()
                        if await dev.start_discharge(current_A=current, cutoff_V=cutoff, timeout_s=timeout):
                            typer.echo("Discharge started.")
                        else:
                            typer.echo("Warning: No ack from device, discharge may not have started.")
                        started_discharge = True

                    try:
                        async for sample in dev.poll_stream(interval=interval):
                            _report(recorder.on_sample(sample))
                            consecutive_errors = 0
                            state_str = "DISCH" if sample.state == 1 else "IDLE "
                            typer.echo(
                                f"\r[{_fmt_clock(sample.elapsed_s)}] {state_str} "
                                f"V={sample.voltage_mV/1000:.3f}V "
                                f"I={sample.current_mA:4d}mA "
                                f"cap={sample.capacity_mAh:5d}mAh "
                                f"T={sample.temp_C}°C   ",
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

            recorder.on_link_lost()
            if consecutive_errors >= max_errors:
                typer.echo(f"\nToo many errors ({max_errors}), giving up.")
                break

            typer.echo(f"\nReconnecting in {reconnect_delay}s... (attempt {consecutive_errors}/{max_errors})")
            await asyncio.sleep(reconnect_delay)

    with no_sleep() as sleep_prevented:
        if sleep_prevented:
            typer.echo("Sleep prevention active.")
        try:
            asyncio.run(_run())
        except KeyboardInterrupt:
            typer.echo("\nStopped.")
        finally:
            _report(recorder.close(abort_reason=APP_CLOSED))
            conn.close()


@app.command("start")
def start_cmd(
    address: str = typer.Option(None, "--address", "-a", help="BLE address/UUID."),
    current: float = typer.Option(1.5, "--current", "-c", help="Discharge current (A)."),
    cutoff: float = typer.Option(10.5, "--cutoff", help="Cutoff voltage (V)."),
    timeout: int = typer.Option(
        MAX_TIMEOUT_S, "--timeout", "-t", min=60, max=MAX_TIMEOUT_S,
        help="Discharge timeout in seconds (max 14400 = 4h).",
    ),
) -> None:
    """Start a discharge on the BD380."""

    async def _run() -> None:
        typer.echo(f"Connecting to {address}...")
        async with _open_device(address, sim=False) as dev:
            typer.echo("Initializing device...")
            await dev.init()
            typer.echo(f"Starting discharge: {current}A, cutoff {cutoff}V, timeout {_fmt_duration(timeout)}...")
            if await dev.start_discharge(current_A=current, cutoff_V=cutoff, timeout_s=timeout):
                typer.echo("Discharge started successfully.")
            else:
                typer.echo("Failed to start discharge (no ack).", err=True)
                raise typer.Exit(1)

    asyncio.run(_run())


@app.command("stop")
def stop_cmd(
    address: str = typer.Option(None, "--address", "-a", help="BLE address/UUID."),
) -> None:
    """Stop the current discharge on the BD380."""

    async def _run() -> None:
        typer.echo(f"Connecting to {address}...")
        async with _open_device(address, sim=False) as dev:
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
        beaks = db.list_beak_readings(conn, bat.id)
        if beaks:
            typer.echo(f"Latest Beak: {_beak_line(beaks[0])} ({_local_time(beaks[0].taken_at)})")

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
            reason = sess.end_reason or sess.status
            typer.echo(f"{date:<12} {dur:<10} {mah:<6} {mwh:<6} {mohm:<6} {reason}")


def _local_time(iso: str | None) -> str:
    from datetime import datetime

    if not iso:
        return "-"
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d %H:%M")


def _beak_line(r) -> str:
    parts = [r.status] if r.status else []
    if r.resistance_mOhm is not None:
        parts.append(f"{r.resistance_mOhm:g} mOhm")
    if r.voltage_V is not None:
        parts.append(f"{r.voltage_V:.2f} V")
    if r.soc_pct is not None:
        parts.append(f"{r.soc_pct:g}% charge")
    return ", ".join(parts) or "(no values)"


def _parse_when(at: str | None):
    """Local 'YYYY-MM-DD HH:MM' (or HH:MM for today) → naive local datetime; None = now."""
    from datetime import datetime

    if at is None:
        return None
    try:
        if len(at) <= 5:
            t = datetime.strptime(at, "%H:%M")
            when = datetime.now().replace(hour=t.hour, minute=t.minute, second=0, microsecond=0)
        else:
            when = datetime.fromisoformat(at)
    except ValueError:
        typer.echo(f"Error: can't read time '{at}'. Use 'YYYY-MM-DD HH:MM' or 'HH:MM'.", err=True)
        raise typer.Exit(1)
    now = datetime.now(when.tzinfo) if when.tzinfo else datetime.now()
    if (when - now).total_seconds() > 60:
        typer.echo(f"Error: {at} is in the future.", err=True)
        raise typer.Exit(1)
    return when


@battery_app.command("beak")
def battery_beak(
    id_or_label: str = typer.Argument(..., help="Battery ID or label."),
    rint: float = typer.Option(None, "--rint", "-r", help="Rint in ohms, as the Beak shows it (0.016)."),
    volts: float = typer.Option(None, "--v0", "-v", help="V0: voltage at 0 A, V."),
    soc: float = typer.Option(None, "--charge", "-c", help="Charge, % (over 100 off the charger)."),
    status: str = typer.Option(None, "--status", "-s", help="Beak status word, e.g. Good."),
    at: str = typer.Option(None, "--at", help="When, local time (default now)."),
    notes: str = typer.Option(None, "--notes", "-n", help="Optional note."),
) -> None:
    """Record a Battery Beak reading. Give any of the values."""
    from . import db

    if all(v is None for v in (rint, volts, soc)) and not (status or notes):
        typer.echo("Error: give at least one of --status, --rint, --v0, --charge, --notes.", err=True)
        raise typer.Exit(1)
    when = _parse_when(at)
    with db.connect() as conn:
        bat = db.resolve_battery(conn, id_or_label)
        if bat is None:
            typer.echo(f"Error: Battery '{id_or_label}' not found.", err=True)
            raise typer.Exit(1)
        rid = db.add_beak_reading(conn, bat.id, taken_at=when, voltage_V=volts, resistance_mOhm=None if rint is None else round(rint * 1000, 3),
                            soc_pct=soc, status=status, notes=notes)
        conn.commit()
        reading = next(r for r in db.list_beak_readings(conn, bat.id) if r.id == rid)
    typer.echo(f"{bat.label}: {_beak_line(reading)}")


def _pct(value: float | None, signed: bool = False) -> str:
    if value is None:
        return "-"
    if signed:
        return "0%" if round(value) == 0 else f"{value:+.0f}%"
    return f"{value:.0f}%"


@battery_app.command("health")
def battery_health_cmd(
    id_or_label: str | None = typer.Argument(None, help="Battery ID or label (omit for all)."),
    all_batteries: bool = typer.Option(False, "--all", "-a", help="Include retired batteries."),
) -> None:
    """Capacity and resistance trends from full discharge tests."""
    from . import db, health

    with db.connect() as conn:
        if id_or_label is None:
            rows = health.all_battery_health(conn, include_retired=all_batteries)
            if not rows:
                typer.echo("No batteries found. Use 'bd380 battery add' to create one.")
                return
            typer.echo(
                f"{'Label':<12} {'Rating':<9} {'vs Ref':>6} {'Std Ah':>6} {'Sag mV':>6} "
                f"{'Tests':>5} {'Latest Ah':>9} {'Change':>7} {'mOhm':>5} {'dR':>5}  Last test"
            )
            typer.echo("-" * 96)
            for h in rows:
                rating = health.RATING_LABELS[h.rating] + ("!" if h.warnings else "")
                std = f"{h.standard_Ah:.1f}" if h.standard_Ah is not None else "-"
                sag = f"{round(h.sag_V * 1000):+d}" if h.sag_V is not None else "-"
                latest = f"{h.latest_Ah:.2f}" if h.latest_Ah is not None else "-"
                typer.echo(
                    f"{h.battery.label[:12]:<12} {rating:<9} {_pct(h.pct_of_reference):>6} "
                    f"{std:>6} {sag:>6} {len(h.tests):>5} {latest:>9} "
                    f"{_pct(h.change_pct, True):>7} {h.latest_mOhm or '-':>5} "
                    f"{_pct(h.r_change_pct, True):>5}  {(h.last_tested or '-')[:10]}"
                )
            standard = rows[0].refs.standard if rows[0].refs else None
            if standard is not None:
                typer.echo(f"\n{standard.title}")
            typer.echo(
                f"\nvs Ref = latest full test vs the reference curve for its settings; Std Ah = "
                f"the same on the standard test.\nMatch from {health.MATCH_PCT:.0f}%, practice "
                f"from {health.RETIRE_PCT:.0f}%, retire below; sag over "
                f"{health.SAG_LIMIT_V * 1000:.0f} mV = practice only. ! = see warnings."
            )
            return

        bat = db.resolve_battery(conn, id_or_label)
        if bat is None:
            typer.echo(f"Error: Battery '{id_or_label}' not found.", err=True)
            raise typer.Exit(1)
        h = health.battery_health(conn, bat)
        rating, reasons = h.assess()
        nominal = f" ({bat.nominal_Ah:g} Ah nominal)" if bat.nominal_Ah else ""
        typer.echo(f"Battery: {bat.label}{nominal}")
        typer.echo(f"Rating: {health.RATING_LABELS[rating]}")
        for reason in reasons:
            typer.echo(f"  - {reason}")
        if not h.tests:
            return
        typer.echo(f"\nFull tests ({len(h.tests)}):")
        typer.echo(
            f"{'Date':<12} {'Current':>7} {'Start V':>8} {'Ah':>7} {'vs Ref':>6} {'mOhm':>5} "
            f"{'Duration':>9}"
        )
        typer.echo("-" * 60)
        for t in h.tests:
            current = f"{t.current_A:g} A" if t.current_A else "-"
            start_v = h.start_V.get(t.id)
            start = "-" if start_v is None else f"{start_v:.2f}" + ("!" if not h.started_full(t) else "")
            typer.echo(
                f"{t.started_at[:10]:<12} {current:>7} {start:>8} "
                f"{t.delivered_mAh / 1000:>7.2f} {_pct(h.pct_for(t)):>6} "
                f"{t.final_mOhm or '-':>5} {_fmt_duration(t.duration_s or 0):>9}"
            )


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
            reason = sess.end_reason or sess.status
            typer.echo(f"{sess_id:<10} {date:<12} {battery_label:<12} {mah:<6} {dur:<10} {reason}")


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

        from .session import END_REASON_LABELS

        typer.echo(f"Session: {sess.id}")
        typer.echo(f"Status: {sess.status}")
        if sess.end_reason:
            typer.echo(f"End reason: {END_REASON_LABELS.get(sess.end_reason, sess.end_reason)}")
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
