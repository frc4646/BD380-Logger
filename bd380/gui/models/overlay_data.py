"""Data model for historical session overlays."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class OverlaySession:
    """Pre-loaded session data ready for plotting as overlay."""

    session_id: str
    label: str  # Display name: "Battery A - 2024-03-15"
    color: str  # Assigned color from palette
    times: np.ndarray  # elapsed_s array
    voltages: np.ndarray  # In V (scaled from mV)
    currents: np.ndarray  # In A (scaled from mA)
    capacities: np.ndarray  # In mAh
    energies: np.ndarray  # In mWh
    powers: np.ndarray  # Computed V*A
