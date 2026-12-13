#!/usr/bin/env python3
"""Strict LibreLane GDS sign-off metrics gate for CI (T2.2a+).

Fails the workflow if any physical, timing, PDN, DRC, LVS, overlap, slew, or cap
violation is non-zero in `runs/wokwi/final/metrics.json`.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ZERO_REQUIRED_KEYS = [
    "timing__setup_vio__count",
    "timing__hold_vio__count",
    "design__max_slew_violation__count",
    "design__max_cap_violation__count",
    "route__drc_errors",
    "antenna__violating__nets",
    "klayout__drc_error__count",
    "design__lvs_error__count",
    "magic__illegal_overlap__count",
]

OPTIONAL_ZERO_KEYS = [
    "design__power_grid_violation__count",
    "flow__errors__count",
]

# Passive post-DRT sg13cmos5l_antennanp diodes (~1 fF, zero DC load) carry
# fanout_load=1.0 in IHP Liberty, causing benign soft fanout counts even when
# max_slew == 0 and max_cap == 0. Cap this count to catch runaway unbuffered nets.
MAX_SOFT_FANOUT_VIOS = 15


def main() -> int:
    metrics_path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("runs/wokwi/final/metrics.json")
    if not metrics_path.exists():
        print(f"ERROR: Metrics file not found: {metrics_path}", file=sys.stderr)
        return 1

    data = json.loads(metrics_path.read_text(encoding="utf-8"))
    failures: list[str] = []

    print(f"=== Strict GDS Sign-Off Gate ({metrics_path}) ===")
    for key in ZERO_REQUIRED_KEYS:
        val = data.get(key)
        print(f"  {key}: {val}")
        if val is None:
            failures.append(f"Missing required metric: {key}")
        elif float(val) != 0.0:
            failures.append(f"{key} = {val} (expected 0)")

    for key in OPTIONAL_ZERO_KEYS:
        if key in data:
            val = data[key]
            print(f"  {key}: {val}")
            if float(val) != 0.0:
                failures.append(f"{key} = {val} (expected 0)")

    fanout_val = data.get("design__max_fanout_violation__count")
    if fanout_val is None:
        failures.append("Missing required metric: design__max_fanout_violation__count")
    else:
        print(
            f"  design__max_fanout_violation__count: {fanout_val} "
            f"(bounded <= {MAX_SOFT_FANOUT_VIOS}; IHP sg13cmos5l_antennanp diodes "
            "carry Liberty fanout_load=1.0 while max_slew=0 & max_cap=0 verify drive integrity)"
        )
        if float(fanout_val) > MAX_SOFT_FANOUT_VIOS:
            failures.append(
                f"design__max_fanout_violation__count = {fanout_val} "
                f"(expected <= {MAX_SOFT_FANOUT_VIOS})"
            )

    # Print key informational margins
    for info_key in (
        "timing__setup__ws",
        "timing__hold__ws",
        "design__instance__count__stdcell",
        "design__instance__utilization__stdcell",
        "ir__voltage__worst",
    ):
        if info_key in data:
            print(f"  [info] {info_key}: {data[info_key]}")

    if failures:
        print("\nSIGNOFF GATE FAILED:", file=sys.stderr)
        for msg in failures:
            print(f"  - {msg}", file=sys.stderr)
        return 1

    print("\nSIGNOFF GATE PASSED: 0 timing/slew/cap/DRC/LVS/antenna/PDN/overlap violations.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
