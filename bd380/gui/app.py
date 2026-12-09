"""Application entry point with qasync event loop integration."""

from __future__ import annotations

import argparse
import asyncio
import sys

from PySide6.QtWidgets import QApplication
import qasync

from . import close_shortcut
from .icon import app_icon
from .main_window import MainWindow


def _parse_args(argv: list[str]) -> tuple[argparse.Namespace, list[str]]:
    parser = argparse.ArgumentParser(prog="bd380-gui", description="BD380 Logger GUI")
    parser.add_argument("--sim", action="store_true", help="Use a simulated BD380 instead of BLE.")
    parser.add_argument("--sim-speed", type=float, default=60.0,
                        help="Simulator time multiplier (default 60x).")
    parser.add_argument("--sim-drop-at", type=int, default=None, metavar="SECONDS",
                        help="Simulate a BLE drop when the discharge reaches this elapsed time.")
    args, qt_args = parser.parse_known_args(argv[1:])
    return args, [argv[0], *qt_args]


def main() -> None:
    """Launch the BD380 Logger GUI."""
    args, qt_argv = _parse_args(sys.argv)
    if args.sim:
        from bd380 import sim

        sim.configure(sim.SimConfig(speed=args.sim_speed, drop_at_s=args.sim_drop_at))

    app = QApplication(qt_argv)
    app.setApplicationName("BD380 Logger")
    app.setWindowIcon(app_icon())
    close_shortcut.install(app)

    # Create qasync event loop that integrates with Qt
    loop = qasync.QEventLoop(app)
    asyncio.set_event_loop(loop)

    window = MainWindow(sim=args.sim)
    window.show_initial()

    with loop:
        loop.run_forever()


if __name__ == "__main__":
    main()
