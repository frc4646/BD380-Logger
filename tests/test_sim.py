"""Simulator tests: frames it produces must decode like the real device's."""

from __future__ import annotations

import asyncio

import pytest

from bd380 import sim
from bd380.device import BD380
from bd380.protocol import Frame, State, decode_status, encode_start_discharge, encode_stop


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def clock():
    return FakeClock()


def make_device(clock, **kw) -> sim.SimDevice:
    return sim.SimDevice(sim.SimConfig(speed=1.0, **kw), clock=clock)


def decode(dev: sim.SimDevice):
    return decode_status(Frame.parse(dev.status_frame(), strict=False), t=0.0)


def test_status_frame_parses_and_decodes_idle(clock):
    dev = make_device(clock)
    s = decode(dev)
    assert s.state == State.IDLE
    assert 12500 < s.voltage_mV < 12900
    assert s.current_mA == 0
    assert s.temp_ext_C == 22


def test_start_command_is_understood(clock):
    dev = make_device(clock)
    dev.handle(encode_start_discharge(current_A=2.5, cutoff_V=11.0, timeout_s=7200))
    s = decode(dev)
    assert s.state == State.DISCHARGING
    assert s.setpoint_A == 2.5
    assert s.cutoff_V == 11.0
    assert s.current_mA == 2500


def test_discharge_accumulates_capacity_and_energy(clock):
    dev = make_device(clock)
    dev.start(2.0, 10.5, 14400)
    clock.t = 1800  # 30 min at 2 A = 1 Ah
    s = decode(dev)
    assert s.elapsed_s == 1800
    assert s.capacity_mAh == pytest.approx(1000, abs=2)
    assert 11800 < s.energy_mWh < 13200


def test_discharge_stops_at_cutoff(clock):
    dev = make_device(clock, nominal_Ah=2.0, health=1.0)
    dev.start(4.0, 10.5, 14400)
    clock.t = 3600
    s = decode(dev)
    assert s.state == State.IDLE
    assert s.elapsed_s < 3600
    assert 1500 < s.capacity_mAh < 2600


def test_discharge_stops_at_timeout(clock):
    dev = make_device(clock)
    dev.start(1.0, 10.5, 14400)  # 1 A won't reach cutoff in 4 h
    clock.t = 20_000
    s = decode(dev)
    assert s.state == State.IDLE
    assert s.elapsed_s == 14400


def test_stop_command(clock):
    dev = make_device(clock)
    dev.start(1.0, 10.5, 14400)
    dev.handle(encode_stop())
    assert decode(dev).state == State.IDLE


def test_link_drop_and_recover(clock):
    dev = make_device(clock, drop_at_s=100, drop_for_s=10)
    dev.start(1.0, 10.5, 14400)
    clock.t = 101
    assert not dev.link_up()
    clock.t = 112
    assert dev.link_up()
    # Discharge kept going while the link was down
    assert decode(dev).elapsed_s == 112


def test_bd380_drives_simulator_end_to_end():
    async def run():
        sim.configure(sim.SimConfig(speed=600.0))
        async with BD380(sim.SIM_ADDRESS, transport_factory=sim.transport_factory) as dev:
            await dev.init()
            assert await dev.start_discharge(2.0, 10.5, 14400)
            first = await dev.poll()
            await asyncio.sleep(0.2)
            second = await dev.poll()
            assert await dev.stop_discharge()
            third = await dev.poll()
        return first, second, third

    first, second, third = asyncio.run(run())
    assert first.state == State.DISCHARGING
    assert second.capacity_mAh > first.capacity_mAh
    assert third.state == State.IDLE


def test_each_run_starts_charged_and_slightly_aged(clock):
    dev = make_device(clock, nominal_Ah=2.0, health=1.0)
    dev.start(4.0, 10.5, 14400)
    clock.t = 3600
    first = decode(dev).capacity_mAh
    dev.start(4.0, 10.5, 14400)
    clock.t = 7200
    second = decode(dev)
    assert second.state == State.IDLE
    assert 0.95 * first < second.capacity_mAh < first
