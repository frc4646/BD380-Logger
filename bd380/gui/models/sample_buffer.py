"""Ring buffer for storing samples for plotting."""

from __future__ import annotations

from collections import deque
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from bd380.protocol import Sample


class SampleBuffer:
    """Ring buffer holding recent samples for plotting.

    Uses deque for O(1) append/popleft and converts to numpy arrays
    on demand for efficient pyqtgraph rendering.
    """

    def __init__(self, max_samples: int = 3600) -> None:
        """Initialize buffer.

        Args:
            max_samples: Maximum samples to retain (default 3600 = 1 hour at 1Hz).
        """
        self.max_samples = max_samples
        self._times: deque[float] = deque(maxlen=max_samples)
        self._voltages: deque[float] = deque(maxlen=max_samples)
        self._currents: deque[float] = deque(maxlen=max_samples)
        self._capacities: deque[float] = deque(maxlen=max_samples)
        self._energies: deque[float] = deque(maxlen=max_samples)
        self._powers: deque[float] = deque(maxlen=max_samples)
        self._elapsed_time = 0.0  # Track time only during discharge
        self._last_sample_t: float | None = None

    def append(self, sample: Sample) -> None:
        """Add a sample to the buffer (only when discharging)."""
        # Only record data when discharging (state == 1)
        if sample.state != 1:
            self._last_sample_t = sample.t
            return

        # Calculate elapsed time during discharge
        if self._last_sample_t is not None:
            delta = sample.t - self._last_sample_t
            if delta > 0:
                self._elapsed_time += delta
        self._last_sample_t = sample.t

        self._times.append(self._elapsed_time)
        voltage_V = sample.voltage_mV / 1000.0
        current_A = sample.current_mA / 1000.0
        self._voltages.append(voltage_V)
        self._currents.append(current_A)
        self._capacities.append(sample.capacity_mAh / 1000.0)  # Convert mAh to Ah
        self._energies.append(sample.energy_mWh / 1000.0)  # Convert mWh to Wh
        self._powers.append(voltage_V * current_A)  # W

    def clear(self) -> None:
        """Clear all buffered data."""
        self._times.clear()
        self._voltages.clear()
        self._currents.clear()
        self._capacities.clear()
        self._energies.clear()
        self._powers.clear()
        self._elapsed_time = 0.0
        self._last_sample_t = None

    def __len__(self) -> int:
        return len(self._times)

    @property
    def times(self) -> np.ndarray:
        return np.array(self._times, dtype=np.float64)

    @property
    def voltages(self) -> np.ndarray:
        return np.array(self._voltages, dtype=np.float64)

    @property
    def currents(self) -> np.ndarray:
        return np.array(self._currents, dtype=np.float64)

    @property
    def capacities(self) -> np.ndarray:
        return np.array(self._capacities, dtype=np.float64)

    @property
    def energies(self) -> np.ndarray:
        return np.array(self._energies, dtype=np.float64)

    @property
    def powers(self) -> np.ndarray:
        return np.array(self._powers, dtype=np.float64)
