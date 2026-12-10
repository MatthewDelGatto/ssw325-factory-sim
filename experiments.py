"""Run the factory under different configurations and save the raw results.

Each configuration changes ONE setting from the baseline and is repeated with
REPLICATIONS different random seeds.  Every run is saved as one row in
results/experiment_runs.csv; analysis.py turns that into tables and plots.

Usage:  python experiments.py
"""
import contextlib
import io
import os
import random

import pandas as pd
import simpy
from factory_controller import FactoryController

SIM_TIME = 8 * 60          # minutes per run (one shift)
REPLICATIONS = 10          # seeds per configuration

BASE = dict(num_chargers=24, num_benches=20, arrival_interval=1, base_travel_rate=0.2)
FAST_ARM = dict(BASE, base_travel_rate=0.02)

# (experiment name, parameter varied, values, baseline it is varied from)
EXPERIMENTS = [
    ("Arrival interval",              "arrival_interval", [1, 2, 3, 4, 5, 10],         BASE),
    ("Number of chargers (n)",        "num_chargers",     [12, 18, 24, 30, 36],        BASE),
    ("Number of test benches (m)",    "num_benches",      [10, 15, 20, 25, 30],        BASE),
    ("Arm travel rate",               "base_travel_rate", [0.02, 0.05, 0.1, 0.2, 0.3], BASE),
    ("Number of chargers, fast arm",  "num_chargers",     [12, 18, 24, 30, 36],        FAST_ARM),
    ("Number of benches, fast arm",   "num_benches",      [10, 15, 20, 25, 30],        FAST_ARM),
]


def run_once(config, seed):
    random.seed(seed)
    env = simpy.Environment()
    fc = FactoryController(env, **config)
    with contextlib.redirect_stdout(io.StringIO()):     # hide the per-event log
        fc.run(until=SIM_TIME)
    return fc.stats(SIM_TIME)


def main():
    os.makedirs("results", exist_ok=True)
    rows = []
    for name, param, values, base in EXPERIMENTS:
        for value in values:
            config = dict(base, **{param: value})
            for seed in range(REPLICATIONS):
                rows.append({"experiment": name, "param": param, "value": value, "seed": seed,
                             **config, **run_once(config, seed)})
        print(f"done: {name}")

    df = pd.DataFrame(rows)
    df.to_csv("results/experiment_runs.csv", index=False)
    print(f"\nSaved {len(df)} runs to results/experiment_runs.csv  (next: python analysis.py)")


if __name__ == "__main__":
    main()
