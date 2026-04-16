"""Power management utilities for preventing system sleep during operations."""

from __future__ import annotations

import subprocess
import sys
from contextlib import contextmanager
from typing import Generator

# Track active caffeinate process
_caffeinate_proc: subprocess.Popen | None = None


def prevent_sleep() -> bool:
    """Prevent system sleep (macOS only).

    Uses caffeinate to prevent idle sleep and display sleep.
    Call allow_sleep() when done.

    Returns:
        True if sleep prevention was started, False if not supported or failed.
    """
    global _caffeinate_proc

    if sys.platform != "darwin":
        return False

    if _caffeinate_proc is not None:
        # Already preventing sleep
        return True

    try:
        # -i: prevent idle sleep
        # -d: prevent display sleep (optional, helps keep BLE active)
        _caffeinate_proc = subprocess.Popen(
            ["caffeinate", "-id"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return True
    except (FileNotFoundError, OSError):
        return False


def allow_sleep() -> None:
    """Allow system sleep again (call after prevent_sleep)."""
    global _caffeinate_proc

    if _caffeinate_proc is not None:
        _caffeinate_proc.terminate()
        try:
            _caffeinate_proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            _caffeinate_proc.kill()
        _caffeinate_proc = None


@contextmanager
def no_sleep() -> Generator[bool, None, None]:
    """Context manager to prevent sleep during a block.

    Usage:
        with no_sleep() as active:
            if active:
                print("Sleep prevention active")
            # ... do work ...

    Yields:
        True if sleep prevention is active, False otherwise.
    """
    active = prevent_sleep()
    try:
        yield active
    finally:
        allow_sleep()
