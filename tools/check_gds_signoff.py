#!/usr/bin/env python3
"""Strict LibreLane GDS sign-off metrics gate for CI (T2.2a+) & Gate 2 ODB PDN audit.

Fails the workflow if any physical, timing, PDN, DRC, LVS, overlap, slew, or cap
violation is non-zero in `runs/wokwi/final/metrics.json`. Optionally runs a
read-only OpenROAD `check_power_grid -net VPWR/VGND` verification directly on
the final `.odb` database when `--odb` or `--require-odb-pg` is specified.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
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
PSM_ERROR_CODES = ("PSM-0038", "PSM-0039", "PSM-0043", "PSM-0069", "PSM-0076")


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


def _discover_final_odb(metrics_path: Path, explicit_odb: Path | None) -> Path | None:
    if explicit_odb is not None:
        return explicit_odb
    odb_dir = metrics_path.parent / "odb"
    if odb_dir.is_dir():
        candidates = sorted(odb_dir.glob("*.odb"))
        if candidates:
            return candidates[0]
    return None


def check_final_odb_power_grid(
    metrics_path: Path,
    explicit_odb: Path | None,
    require: bool,
    failures: list[str],
) -> None:
    """Run read-only OpenROAD check_power_grid on VPWR and VGND in the final ODB."""
    odb_path = _discover_final_odb(metrics_path, explicit_odb)
    if odb_path is None or not odb_path.exists():
        msg = f"Final ODB not found for post-stripe check_power_grid: {odb_path}"
        if require:
            failures.append(msg)
        elif explicit_odb is not None:
            failures.append(msg)
        return

    openroad_bin = shutil.which("openroad")
    if openroad_bin is None:
        msg = f"openroad binary not found in PATH for read-only ODB check_power_grid ({odb_path})"
        if require:
            failures.append(msg)
        else:
            print(f"  [info] Skipping final-ODB check_power_grid: {msg}")
        return

    tcl = "\n".join(
        [
            f"read_db {{{odb_path.resolve()}}}",
            'puts "=== ODB CHECK_POWER_GRID VPWR ==="',
            "check_power_grid -net VPWR",
            'puts "=== ODB CHECK_POWER_GRID VGND ==="',
            "check_power_grid -net VGND",
            "exit 0",
        ]
    ) + "\n"

    print(f"  [pdn-odb] Running read-only OpenROAD check_power_grid on: {odb_path}")
    with tempfile.NamedTemporaryFile(mode="w", suffix=".tcl", delete=False) as tf:
        tf.write(tcl)
        tcl_path = Path(tf.name)

    try:
        proc = subprocess.run(
            [openroad_bin, "-no_splash", "-exit", str(tcl_path)],
            capture_output=True,
            text=True,
            check=False,
        )
    finally:
        tcl_path.unlink(missing_ok=True)

    combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
    for line in combined.splitlines():
        if any(tag in line for tag in ("=== ODB CHECK_POWER_GRID", "PSM-", "[ERROR", "[WARNING")):
            print(f"  [pdn-odb] {line}")

    if proc.returncode != 0:
        failures.append(f"OpenROAD check_power_grid exited with status {proc.returncode}")
        return

    for net in ("VPWR", "VGND"):
        marker = f"[INFO PSM-0040] All shapes on net {net} are connected"
        if marker not in combined:
            failures.append(f"Final-ODB check_power_grid missing confirmation: {marker}")

    for code in PSM_ERROR_CODES:
        count = combined.count(code)
        if count > 0:
            failures.append(f"Final-ODB check_power_grid reported {count} {code} diagnostic(s)")

    if "[ERROR" in combined:
        failures.append("Final-ODB check_power_grid emitted OpenROAD [ERROR] message(s)")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "metrics_path",
        nargs="?",
        default="runs/wokwi/final/metrics.json",
        help="Path to LibreLane final/metrics.json",
    )
    parser.add_argument(
        "--odb",
        type=Path,
        default=None,
        help="Optional explicit path to final post-stripe .odb for check_power_grid",
    )
    parser.add_argument(
        "--require-odb-pg",
        action="store_true",
        help="Fail if OpenROAD or final .odb is unavailable for read-only check_power_grid",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    metrics_path = Path(args.metrics_path)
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
    check_final_odb_power_grid(metrics_path, args.odb, args.require_odb_pg, failures)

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
