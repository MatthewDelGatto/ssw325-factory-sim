"""Analyze the simulation data with pandas and matplotlib.

Inputs:   results/experiment_runs.csv   (from experiments.py)
Outputs:  results/experiment_summary.csv     mean and std of each metric per configuration
          results/baseline_devices.csv       one row per device from a baseline shift
          results/phase_breakdown.csv        where a device's time goes, baseline vs fast arm
          results/plots/*.png                charts

Usage:  python analysis.py
"""
import contextlib
import io
import os
import random

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd
import simpy

from factory_controller import FactoryController

OUT = "results"
PLOTS = os.path.join(OUT, "plots")
ORANGE, TEAL, GRAY, DARK = "#F28C28", "#2A9D8F", "#8A99A8", "#1B2430"


def summarize(runs):
    metrics = ["throughput_per_hour", "avg_cycle_time", "arm_utilization",
               "charger_utilization", "bench_utilization", "idle_rack_size"]
    summary = (runs.groupby(["experiment", "param", "value"], sort=False)[metrics]
                   .agg(["mean", "std"]).round(3))
    summary.columns = [f"{m}_{s}" for m, s in summary.columns]
    summary = summary.reset_index()
    summary.to_csv(os.path.join(OUT, "experiment_summary.csv"), index=False)
    return summary


def plot_throughput_grid(summary):
    names = list(dict.fromkeys(summary["experiment"]))
    fig, axes = plt.subplots(2, 3, figsize=(14, 8))
    for ax, name in zip(axes.flat, names):
        s = summary[summary["experiment"] == name]
        ax.errorbar(s["value"], s["throughput_per_hour_mean"], yerr=s["throughput_per_hour_std"],
                    marker="o", color=ORANGE, capsize=4, linewidth=2)
        ax.set_title(name, fontsize=12)
        ax.set_xlabel(s["param"].iloc[0])
        ax.set_ylabel("devices tested / hour")
        ax.set_ylim(bottom=0)
        ax.grid(alpha=0.3)
    fig.suptitle("Throughput by configuration (mean ± std over 10 seeds, 8-hour shift)", fontsize=14)
    fig.tight_layout()
    fig.savefig(os.path.join(PLOTS, "throughput_by_experiment.png"), dpi=150)
    plt.close(fig)


def plot_utilization_vs_arm(summary):
    s = summary[summary["experiment"] == "Arm travel rate"].sort_values("value")
    fig, ax = plt.subplots(figsize=(7, 4.5))
    for col, label, color in [("arm_utilization_mean", "Robotic arm", ORANGE),
                              ("charger_utilization_mean", "Chargers (avg)", TEAL),
                              ("bench_utilization_mean", "Test benches (avg)", GRAY)]:
        ax.plot(s["value"], s[col] * 100, marker="o", label=label, color=color, linewidth=2)
    ax.set_xlabel("arm travel rate (min per grid unit)")
    ax.set_ylabel("utilization (%)")
    ax.set_ylim(0, 105)
    ax.set_title("Who is busy? Utilization vs. arm speed")
    ax.legend()
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(os.path.join(PLOTS, "utilization_vs_arm_speed.png"), dpi=150)
    plt.close(fig)


def device_table(config, seed=42, sim_time=480):
    random.seed(seed)
    env = simpy.Environment()
    fc = FactoryController(env, **config)
    with contextlib.redirect_stdout(io.StringIO()):
        fc.run(until=sim_time)
    df = pd.DataFrame([vars(d) for d in fc.done_rack.get_finished()])
    df["wait_for_charger_and_arm"] = df["charge_start"] - df["arrival_time"]
    df["charging"] = df["charge_end"] - df["charge_start"]
    df["wait_for_bench_and_arm"] = df["test_start"] - df["charge_end"]
    df["testing"] = df["test_end"] - df["test_start"]
    df["wait_for_arm_to_done"] = df["done_time"] - df["test_end"]
    df["cycle_time"] = df["done_time"] - df["arrival_time"]
    return df


PHASES = ["wait_for_charger_and_arm", "charging", "wait_for_bench_and_arm", "testing", "wait_for_arm_to_done"]
PHASE_LABELS = ["Wait: charger + arm", "Charging", "Wait: bench + arm", "Testing", "Wait: arm to Done Rack"]
PHASE_COLORS = [ORANGE, TEAL, "#E9C46A", GRAY, "#E76F51"]


def phase_analysis():
    base = device_table(dict(num_chargers=24, num_benches=20, arrival_interval=1, base_travel_rate=0.2))
    fast = device_table(dict(num_chargers=24, num_benches=20, arrival_interval=1, base_travel_rate=0.02))
    base.drop(columns=["env"], errors="ignore").to_csv(os.path.join(OUT, "baseline_devices.csv"), index=False)

    breakdown = pd.DataFrame({"baseline (rate 0.2)": base[PHASES].mean(),
                              "fast arm (rate 0.02)": fast[PHASES].mean()}).round(1)
    breakdown.index = PHASE_LABELS
    breakdown.loc["Total cycle time"] = breakdown.sum()
    breakdown.to_csv(os.path.join(OUT, "phase_breakdown.csv"))

    fig, ax = plt.subplots(figsize=(8, 3.6))
    left = [0, 0]
    labels = ["Baseline arm\n(0.2 min/unit)", "Fast arm\n(0.02 min/unit)"]
    for phase, label, color in zip(PHASES, PHASE_LABELS, PHASE_COLORS):
        vals = [base[phase].mean(), fast[phase].mean()]
        ax.barh(labels, vals, left=left, color=color, label=label)
        left = [l + v for l, v in zip(left, vals)]
    ax.set_xlabel("average minutes per device")
    ax.set_title("Where a device's time goes (devices finished in one 8-hour shift)")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.25), ncol=3, fontsize=9, frameon=False)
    ax.invert_yaxis()
    fig.tight_layout()
    fig.savefig(os.path.join(PLOTS, "time_breakdown.png"), dpi=150)
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(7, 4))
    ax.hist(base["cycle_time"], bins=20, color=ORANGE, alpha=0.85, label="baseline arm")
    ax.hist(fast["cycle_time"], bins=20, color=TEAL, alpha=0.7, label="fast arm")
    ax.set_xlabel("cycle time (minutes, arrival to Done Rack)")
    ax.set_ylabel("devices")
    ax.set_title("Cycle time distribution")
    ax.legend()
    fig.tight_layout()
    fig.savefig(os.path.join(PLOTS, "cycle_time_hist.png"), dpi=150)
    plt.close(fig)
    return breakdown, base, fast


def main():
    os.makedirs(PLOTS, exist_ok=True)
    runs = pd.read_csv(os.path.join(OUT, "experiment_runs.csv"))
    summary = summarize(runs)
    plot_throughput_grid(summary)
    plot_utilization_vs_arm(summary)
    breakdown, base, fast = phase_analysis()

    pd.set_option("display.width", 140)
    cols = ["experiment", "value", "throughput_per_hour_mean", "throughput_per_hour_std",
            "arm_utilization_mean", "charger_utilization_mean", "bench_utilization_mean"]
    print(summary[cols].to_string(index=False))
    print("\nAverage minutes per device by phase:\n")
    print(breakdown.to_string())
    print(f"\nDevices finished: baseline {len(base)}, fast arm {len(fast)}")
    print(f"\nSaved tables to {OUT}/ and charts to {PLOTS}/")


if __name__ == "__main__":
    main()
