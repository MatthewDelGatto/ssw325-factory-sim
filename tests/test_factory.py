"""Unit, integration and property tests for the factory simulation.  Run with:  pytest -v"""
import contextlib
import io
import random

import pytest
import simpy

from charging_station import ChargingStation
from device import Device
from done_rack import DoneRack
from factory_controller import FactoryController
from idle_rack import IdleRack
from move_command import MoveCommand
from robotic_arm import RoboticArm
from test_branch import TestStation

TestStation.__test__ = False   # not a pytest test class, despite the name
from verification import CONFIGS, check_run, run_and_check


def run_factory(seed=0, sim_time=240, **config):
    random.seed(seed)
    env = simpy.Environment()
    fc = FactoryController(env, **config)
    with contextlib.redirect_stdout(io.StringIO()):
        fc.run(until=sim_time)
    return fc


# ---------------- Unit tests: RoboticArm ----------------

def test_travel_time_uses_manhattan_distance_within_5_percent():
    arm = RoboticArm(simpy.Environment(), "A", base_travel_rate=1.0)
    for _ in range(1000):
        t = arm.travel_time((0, 0), (3, 4))          # distance 7
        assert 7 * 0.95 <= t <= 7 * 1.05


def test_travel_time_zero_for_same_position():
    arm = RoboticArm(simpy.Environment(), "A")
    assert arm.travel_time((2, 3), (2, 3)) == 0


def test_arm_move_loads_destination_and_updates_position():
    env = simpy.Environment()
    rack = IdleRack(env, position=(0, 0))
    cs = ChargingStation(env, "C1", (2, 0))
    arm = RoboticArm(env, "A", position=(0, 0), base_travel_rate=1.0)
    d = Device(1)
    cs.reserve_charging(d)
    cmd = MoveCommand(d, rack, cs, issued_at=0)
    with contextlib.redirect_stdout(io.StringIO()):
        env.process(arm.execute(cmd))
        env.run()
    assert cs.current_device is d
    assert arm.position == (2, 0)
    assert arm.held_device is None
    assert d.location == "C1"
    assert 2 * 0.95 <= arm.busy_time <= 2 * 1.05
    assert cmd.completed_at == pytest.approx(arm.busy_time)


def test_arm_performs_only_one_move_at_a_time():
    env = simpy.Environment()
    rack = IdleRack(env, position=(0, 0))
    c1, c2 = ChargingStation(env, "C1", (5, 0)), ChargingStation(env, "C2", (6, 0))
    arm = RoboticArm(env, "A", base_travel_rate=1.0)
    m1 = MoveCommand(Device(1), rack, c1, issued_at=0)
    m2 = MoveCommand(Device(2), rack, c2, issued_at=0)
    with contextlib.redirect_stdout(io.StringIO()):
        env.process(arm.execute(m1))
        env.process(arm.execute(m2))       # issued at the same time -> must wait
        env.run()
    assert m2.started_at >= m1.completed_at


# ---------------- Unit tests: stations, racks, device ----------------

def test_charging_station_reserve_unload_and_utilization():
    env = simpy.Environment()
    cs = ChargingStation(env, "C1", (2, 0))
    d = Device(1)
    cs.reserve_charging(d)
    assert not cs.is_available_charging()
    env.run(until=10)
    assert cs.unload_charging() is d
    assert cs.is_available_charging()
    assert cs.busy_time == pytest.approx(10)
    env.run(until=20)
    assert cs.utilization(20) == pytest.approx(0.5)


def test_charge_device_fully_charges_battery():
    env = simpy.Environment()
    cs = ChargingStation(env, "C1", (2, 0))
    d = Device(1)
    with contextlib.redirect_stdout(io.StringIO()):
        env.process(cs.charge_device(d))
        env.run()
    assert d.state == "CHARGED" and d.is_fully_charged()
    assert d.charge_end >= d.charge_start


def test_test_station_records_result_and_times():
    env = simpy.Environment()
    ts = TestStation(env, "T(1-1)", (2, 5))
    d = Device(1)
    with contextlib.redirect_stdout(io.StringIO()):
        env.process(ts.test(d))
        env.run()
    assert d.state == "TESTED"
    assert d.test_result in (True, False)
    assert d.test_end >= d.test_start


def test_done_rack_collects_devices():
    rack = DoneRack()
    d = Device(7)
    rack.put(d)
    assert rack.get_finished() == [d]


def test_device_cycle_time_and_charge_check():
    d = Device(1)
    assert d.cycle_time() is None and not d.is_fully_charged()
    d.arrival_time, d.done_time, d.battery_level = 5, 65, 100
    assert d.cycle_time() == 60 and d.is_fully_charged()


# ---------------- Controller ----------------

def test_factory_layout_matches_spec():
    fc = FactoryController(simpy.Environment())
    assert [c.station_id for c in fc.charging_stations] == [f"C{i}" for i in range(1, 25)]
    names = [t.station_id for t in fc.test_stations]
    assert len(names) == 20 and names[0] == "T(1-1)" and names[-1] == "T(4-5)"
    positions = [s.position for s in fc.charging_stations + fc.test_stations]
    assert len(set(positions)) == len(positions)          # no two stations share a spot


def test_can_test_requires_full_charge():
    fc = FactoryController(simpy.Environment())
    d = Device(1)
    d.state, d.battery_level = "CHARGING", 40
    assert not fc.can_test(d)
    d.state, d.battery_level = "CHARGED", 100
    assert fc.can_test(d)


def test_device_lifecycle_timestamps_are_in_order():
    fc = run_factory(sim_time=600, arrival_interval=10)
    done = fc.done_rack.get_finished()
    assert done, "at least one device should finish"
    for d in done:
        assert d.arrival_time <= d.charge_start <= d.charge_end <= d.test_start <= d.test_end <= d.done_time
        assert d.state == "DONE" and d.location == "DoneRack"


def test_same_seed_gives_same_results():
    a, b = run_factory(seed=3), run_factory(seed=3)
    assert a.stats(240) == b.stats(240)


def test_faster_arm_increases_throughput():
    slow = run_factory(sim_time=480, base_travel_rate=0.3).tested
    fast = run_factory(sim_time=480, base_travel_rate=0.05).tested
    assert fast > slow


# ---------------- Property verification ----------------

@pytest.mark.parametrize("config_name", list(CONFIGS))
@pytest.mark.parametrize("seed", range(10))
def test_safety_and_liveness_properties_hold(config_name, seed):
    violations, _ = run_and_check(CONFIGS[config_name], seed, sim_time=480)
    assert violations == {k: 0 for k in violations}, violations


# Fault injection: prove the checker is not vacuous -- it must catch deliberately broken runs.

def test_checker_detects_test_before_full_charge():
    fc = run_factory(sim_time=600, arrival_interval=10)
    d = fc.done_rack.get_finished()[0]
    d.test_start = d.charge_end - 1           # pretend testing started before charging ended
    assert check_run(fc)["S1_charge_before_test"] >= 1


def test_checker_detects_two_devices_on_one_charger():
    fc = run_factory(sim_time=600, arrival_interval=10)
    a, b = fc.done_rack.get_finished()[:2]
    b.charger_id = a.charger_id
    b.charge_start, b.charge_end = a.charge_start, a.charge_end   # same charger, same time
    assert check_run(fc)["S2_station_capacity"] >= 1


def test_checker_detects_overlapping_arm_moves():
    fc = run_factory(sim_time=600, arrival_interval=10)
    m1, m2 = fc.move_log[0], fc.move_log[1]
    m2.started_at = m1.started_at             # two moves at once
    assert check_run(fc)["S3_arm_mutual_exclusion"] >= 1


def test_checker_detects_lost_device():
    fc = run_factory(sim_time=600, arrival_interval=10)
    fc.done_rack.finished.pop()               # a finished device vanishes
    assert check_run(fc)["L1_conservation"] >= 1
