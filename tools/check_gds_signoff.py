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
    "flow__errors__count",
]

# Passive post-DRT sg13cmos5l_antennanp diodes (~1 fF, zero DC load) carry
# fanout_load=1.0 in IHP Liberty, causing benign soft fanout counts even when
# max_slew == 0 and max_cap == 0. Cap this count to catch runaway unbuffered nets.
MAX_SOFT_FANOUT_VIOS = 15
MAX_IR_DROP_VOLTS = 0.06
PSM_ERROR_CODES = ("PSM-0038", "PSM-0039", "PSM-0043", "PSM-0069")


def check_post_stripe_pdn(metrics_path: Path, data: dict, failures: list[str]) -> None:
    """Verify post-ExtendPowerStripes PDN connectivity via OpenROAD.IRDropReport."""
    run_dir = metrics_path.parent.parent
    irdrop_logs = sorted(run_dir.glob("*-openroad-irdropreport/openroad-irdropreport.log"))
    if irdrop_logs:
        log_path = irdrop_logs[-1]
        log_text = log_path.read_text(encoding="utf-8", errors="replace")
        print(f"  [pdn] Verifying post-stripe IRDropReport log: {log_path}")
        for net in ("VPWR", "VGND"):
            marker = f"[INFO PSM-0040] All shapes on net {net} are connected"
            if marker not in log_text:
                failures.append(f"IRDropReport missing connectivity confirmation: {marker}")
            else:
                print(f"  [pdn] {marker}")
        for code in PSM_ERROR_CODES:
            count = log_text.count(code)
            if count > 0:
                failures.append(f"IRDropReport reported {count} {code} error/warning(s)")
        raw_pg = data.get("design__power_grid_violation__count")
        if raw_pg is not None:
            print(
                f"  [info] pre-stripe Checker.PowerGridViolations count: {raw_pg} "
                "(superseded by post-ExtendPowerStripes OpenROAD.IRDropReport)"
            )
    else:
        val = data.get("design__power_grid_violation__count")
        if val is not None:
            print(f"  design__power_grid_violation__count: {val}")
            if float(val) != 0.0:
                failures.append(f"design__power_grid_violation__count = {val} (expected 0)")

    ir_keys = sorted(
        k for k in data if k.startswith("ir__drop__worst") or k.startswith("ir__voltage__worst")
    )
    for k in ir_keys:
        val = data[k]
        print(f"  [info] {k}: {val}")
        if k.startswith("ir__drop__worst") and val is not None and float(val) > MAX_IR_DROP_VOLTS:
            failures.append(f"{k} = {val} V exceeds {MAX_IR_DROP_VOLTS} V (5% of 1.2 V)")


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

    check_post_stripe_pdn(metrics_path, data, failures)

    fanout_val = data.get("design__max_fanout_violation__count")
    if fanout_val is None:
        failures.append("Missing required metric: design__max_fanout_violation__count")
    else:
        print(
            f"  design__max_fanout_violation__count: {fanout_val} "
            f"(bounded <= {MAX_SOFT_FANOUT_VIOS}; IHP sg13cmos5l_antennanp diodes "
            "carry Liberty fanout_load=1.0 while max_slew=0 & max_cap=0 verify drive integrity)"
        )
        if float(val := fanout_val) > MAX_SOFT_FANOUT_VIOS:
            failures.append(
                f"design__max_fanout_violation__count = {val} "
                f"(expected <= {MAX_SOFT_FANOUT_VIOS})"
            )

    # Print key informational margins and area/routing metrics
    info_prefixes = ("timing__setup__ws", "timing__hold__ws", "design__instance__utilization")
    info_exact = ("route__wirelength", "design__instance__count__stdcell")
    printed_info: set[str] = set()
    for key in sorted(data):
        if key in info_exact or key.startswith(info_prefixes):
            printed_info.add(key)
            print(f"  [info] {key}: {data[key]}")
    for key in info_exact:
        if key in data and key not in printed_info:
            print(f"  [info] {key}: {data[key]}")

    if failures:
        print("\nSIGNOFF GATE FAILED:", file=sys.stderr)
        for msg in failures:
            print(f"  - {msg}", file=sys.stderr)
        return 1

    print("\nSIGNOFF GATE PASSED: 0 timing/slew/cap/DRC/LVS/antenna/PDN/overlap violations.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
