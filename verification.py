"""Verify safety and liveness properties of the factory simulation.

Properties checked on every run:
  S1  Charge-before-test: every device that starts testing has finished charging
      (charge_end <= test_start) and has a 100% battery.
  S2  Station capacity: no charger ever charges two devices at once, and no bench
      ever tests two devices at once (occupancy intervals never overlap).
  S3  Arm mutual exclusion: the single arm never runs two moves at the same time.
  S4  Runtime guard: the controller's can_test() check never had to block a device.
  L1  Conservation: no device is lost or duplicated -- every unfinished device is in the
      idle rack, on a station, or in the arm's gripper (or is the one the dispatcher holds).
  L2  Progress: if the run is long enough, devices actually finish (tested > 0).

Usage:  python verification.py      (writes results/verification_results.csv)
"""
import contextlib
import csv
import io
import os
import random

import simpy
from factory_controller import FactoryController

EPS = 1e-9


def _overlaps(intervals):
    """Count overlapping pairs in a list of (start, end) intervals."""
    intervals = sorted(intervals)
    bad = 0
    for (s1, e1), (s2, e2) in zip(intervals, intervals[1:]):
        if s2 < e1 - EPS:
            bad += 1
    return bad


def check_run(fc):
    """Return a dict of property name -> number of violations for a finished run."""
    devices = fc.devices
    v = {}

    # S1: charge before test
    v["S1_charge_before_test"] = sum(
        1 for d in devices
        if d.test_start is not None
        and (d.charge_end is None or d.charge_end > d.test_start + EPS or d.battery_level < 100)
    )

    # S2: one device per charger / bench at a time
    by_charger, by_bench = {}, {}
    for d in devices:
        if d.charge_start is not None:
            end = d.charge_end if d.charge_end is not None else fc.env.now
            by_charger.setdefault(d.charger_id, []).append((d.charge_start, end))
        if d.test_start is not None:
            end = d.test_end if d.test_end is not None else fc.env.now
            by_bench.setdefault(d.bench_id, []).append((d.test_start, end))
    v["S2_station_capacity"] = (sum(_overlaps(iv) for iv in by_charger.values())
                                + sum(_overlaps(iv) for iv in by_bench.values()))

    # S3: arm does one move at a time
    moves = [(c.started_at, c.completed_at if c.completed_at is not None else fc.env.now)
             for c in fc.move_log if c.started_at is not None]
    v["S3_arm_mutual_exclusion"] = _overlaps(moves)

    # S4: runtime guard never fired
    v["S4_runtime_guard"] = fc.safety_violations

    # L1: conservation -- no device is lost or duplicated.
    # Every unfinished device must be somewhere: the idle rack, a charger/bench, or the arm's gripper.
    # The only exception is the single device the dispatcher is holding while it waits for a free charger.
    located = {id(d) for d in fc.idle_rack.queue.items}
    located |= {id(st.current_device) for st in fc.charging_stations + fc.test_stations if st.current_device}
    if fc.arm.held_device is not None:
        located.add(id(fc.arm.held_device))
    finished = {id(d) for d in fc.done_rack.get_finished()}
    lost = [d for d in devices if id(d) not in located and id(d) not in finished]
    pending_ok = len(lost) <= 1 and all(d.state == "IDLE" for d in lost)
    duplicated = len(finished & located)
    v["L1_conservation"] = (0 if pending_ok else len(lost)) + duplicated + abs(fc.arrived - len(devices))
    return v


def run_and_check(config, seed, sim_time):
    random.seed(seed)
    env = simpy.Environment()
    fc = FactoryController(env, **config)
    with contextlib.redirect_stdout(io.StringIO()):
        fc.run(until=sim_time)
    v = check_run(fc)
    v["L2_progress"] = 0 if fc.tested > 0 else 1
    return v, fc


# configurations chosen to stress the properties: heavy contention, fast arm, light load
CONFIGS = {
    "baseline (n=24, m=20)":       dict(num_chargers=24, num_benches=20, arrival_interval=1, base_travel_rate=0.2),
    "high contention (n=4, m=2)":  dict(num_chargers=4,  num_benches=2,  arrival_interval=1, base_travel_rate=0.2),
    "fast arm (rate=0.02)":        dict(num_chargers=24, num_benches=20, arrival_interval=1, base_travel_rate=0.02),
    "light load (arrival=10 min)": dict(num_chargers=24, num_benches=20, arrival_interval=10, base_travel_rate=0.2),
}
SEEDS = range(100)
SIM_TIME = 8 * 60


def main():
    os.makedirs("results", exist_ok=True)
    rows = []
    print(f"Checking {len(CONFIGS)} configurations x {len(SEEDS)} seeds, {SIM_TIME} min each\n")
    for name, config in CONFIGS.items():
        totals, devices_checked, moves_checked = {}, 0, 0
        for seed in SEEDS:
            v, fc = run_and_check(config, seed, SIM_TIME)
            for k, n in v.items():
                totals[k] = totals.get(k, 0) + n
            devices_checked += len(fc.devices)
            moves_checked += len(fc.move_log)
        rows.append({"config": name, "runs": len(SEEDS), "devices_checked": devices_checked,
                     "moves_checked": moves_checked, **totals})
        status = "PASS" if all(n == 0 for n in totals.values()) else "FAIL"
        print(f"{status}  {name:30} {devices_checked:7d} devices, {moves_checked:7d} arm moves, violations: {totals}")

    with open("results/verification_results.csv", "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    print("\nSaved results/verification_results.csv")


if __name__ == "__main__":
    main()
