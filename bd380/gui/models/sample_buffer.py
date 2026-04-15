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

    def append(self, sample: Sample) -> None:
        """Add a sample to the buffer."""
        self._times.append(sample.t)
        self._voltages.append(sample.voltage_mV / 1000.0)  # mV -> V
        self._currents.append(sample.current_mA / 1000.0)  # mA -> A
        self._capacities.append(float(sample.capacity_mAh))

    def clear(self) -> None:
        """Clear all buffered data."""
        self._times.clear()
        self._voltages.clear()
        self._currents.clear()
        self._capacities.clear()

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
