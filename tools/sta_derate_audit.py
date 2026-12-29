#!/usr/bin/env python3
"""Read-only OpenSTA multi-corner timing derate sensitivity audit (Gate 2 F-05).

Runs OpenSTA (`sta` or `openroad`) read-only on the frozen Attempt #17 post-RCX
netlist + SPEF + sign-off SDC across all three nominal-RC corners (`nom_slow`,
`nom_typ`, `nom_fast`) under baseline (`1.00/1.00`), `0.95/1.05`, and `0.90/1.10`
early/late timing derates.
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

CLOCK_PERIOD_NS = 16.667

CORNERS = [
    ("nom_slow_1p08V_125C", "slow"),
    ("nom_typ_1p20V_25C", "typ"),
    ("nom_fast_1p32V_m40C", "fast"),
]


def _pick_single(pattern_root: Path, rel_glob: str, label: str) -> Path:
    matches = sorted(pattern_root.glob(rel_glob))
    if not matches:
        raise FileNotFoundError(f"No {label} matched {pattern_root}/{rel_glob}")
    if len(matches) > 1:
        # Prefer standard 1p2/3p3 or non-ccs Liberty if multiple match
        preferred = [m for m in matches if "ccs" not in m.name.lower()]
        if preferred:
            matches = preferred
    return matches[0]


def find_corner_libs(pdk_root: Path, corner_tag: str) -> tuple[Path, Path, Path]:
    refs = pdk_root / "ihp-sg13cmos5l" / "libs.ref"
    if not refs.is_dir():
        raise FileNotFoundError(f"PDK libs.ref directory not found: {refs}")
    stdcell_lib = _pick_single(refs, f"sg13cmos5l_stdcell/lib/*_{corner_tag}_*.lib", f"stdcell {corner_tag}")
    io_lib = _pick_single(refs, f"sg13cmos5l_io/lib/*_{corner_tag}_*.lib", f"io {corner_tag}")
    sram_lib = _pick_single(
        refs,
        f"sg13cmos5l_sram/lib/RM_IHPSG13_1P_512x32_c2_bm_bist_{corner_tag}_*.lib",
        f"sram {corner_tag}",
    )
    return stdcell_lib, io_lib, sram_lib


def _extract_float(pattern: str, text: str) -> float | None:
    m = re.search(pattern, text, re.MULTILINE)
    return float(m.group(1)) if m else None


def _extract_section_slack(section_header: str, next_header: str | None, text: str) -> float | None:
    if section_header not in text:
        return None
    sub = text.split(section_header, 1)[1]
    if next_header and next_header in sub:
        sub = sub.split(next_header, 1)[0]
    return _extract_float(r"^\s*([-+]?\d+\.\d+)\s+slack\b", sub)


def run_single(
    sta_bin: str,
    is_openroad: bool,
    netlist: Path,
    spef: Path,
    sdc: Path,
    top: str,
    libs: tuple[Path, Path, Path],
    corner_name: str,
    early: float,
    late: float,
) -> dict[str, float | str | None]:
    std_lib, io_lib, sram_lib = libs
    lines = [
        f"read_liberty {{{std_lib.resolve()}}}",
        f"read_liberty {{{io_lib.resolve()}}}",
        f"read_liberty {{{sram_lib.resolve()}}}",
        f"read_verilog {{{netlist.resolve()}}}",
        f"link_design {top}",
        f"read_spef {{{spef.resolve()}}}",
        f"read_sdc {{{sdc.resolve()}}}",
        "set_propagated_clock [all_clocks]",
    ]
    if abs(early - 1.0) > 1e-9:
        lines.append(f"set_timing_derate -early {early:.4f}")
    if abs(late - 1.0) > 1e-9:
        lines.append(f"set_timing_derate -late {late:.4f}")
    lines.extend(
        [
            f'puts "=== METRICS {corner_name} {early:.2f}/{late:.2f} ==="',
            'puts -nonewline "WNS_MAX: "; report_worst_slack -max -digits 4',
            'puts -nonewline "WNS_MIN: "; report_worst_slack -min -digits 4',
            'puts -nonewline "TNS_MAX: "; report_tns -max -digits 4',
            'puts -nonewline "TNS_MIN: "; report_tns -min -digits 4',
            'puts "--- R2R MAX ---"',
            "report_checks -path_delay max -from [all_registers] -to [all_registers] -digits 4 -fields {capacitance slew input_pins nets}",
            'puts "--- R2R MIN ---"',
            "report_checks -path_delay min -from [all_registers] -to [all_registers] -digits 4",
            'puts "--- END ---"',
            "exit 0",
        ]
    )

    with tempfile.NamedTemporaryFile(mode="w", suffix=".tcl", delete=False) as tf:
        tf.write("\n".join(lines) + "\n")
        tcl_path = Path(tf.name)

    cmd = [sta_bin, "-no_splash", "-exit", str(tcl_path)] if is_openroad else [sta_bin, "-exit", str(tcl_path)]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    finally:
        tcl_path.unlink(missing_ok=True)

    out = (proc.stdout or "") + "\n" + (proc.stderr or "")
    if proc.returncode != 0:
        print(out, file=sys.stderr)
        raise RuntimeError(f"STA failed for {corner_name} {early:.2f}/{late:.2f} (rc={proc.returncode})")

    wns_max = _extract_float(r"worst slack max\s+([-+]?\d+\.\d+)", out)
    if wns_max is None:
        wns_max = _extract_float(r"WNS_MAX:\s*([-+]?\d+\.\d+)", out)
    wns_min = _extract_float(r"worst slack min\s+([-+]?\d+\.\d+)", out)
    if wns_min is None:
        wns_min = _extract_float(r"WNS_MIN:\s*([-+]?\d+\.\d+)", out)
    tns_max = _extract_float(r"tns max\s+([-+]?\d+\.\d+)", out)
    if tns_max is None:
        tns_max = _extract_float(r"TNS_MAX:\s*([-+]?\d+\.\d+)", out)
    tns_min = _extract_float(r"tns min\s+([-+]?\d+\.\d+)", out)
    if tns_min is None:
        tns_min = _extract_float(r"TNS_MIN:\s*([-+]?\d+\.\d+)", out)

    r2r_max = _extract_section_slack("--- R2R MAX ---", "--- R2R MIN ---", out)
    r2r_min = _extract_section_slack("--- R2R MIN ---", "--- END ---", out)
    fmax_r2r = (1000.0 / (CLOCK_PERIOD_NS - r2r_max)) if (r2r_max is not None and CLOCK_PERIOD_NS - r2r_max > 0) else None
    return {
        "corner": corner_name,
        "derate": f"{early:.2f}/{late:.2f}",
        "wns_max": wns_max,
        "tns_max": tns_max,
        "r2r_max": r2r_max,
        "fmax_r2r": fmax_r2r,
        "wns_min": wns_min,
        "tns_min": tns_min,
        "r2r_min": r2r_min,
    }


def fmt(val: float | None, suffix: str = " ns") -> str:
    return f"{val:+.4f}{suffix}" if val is not None else "N/A"


def fmt_fmax(val: float | None) -> str:
    return f"{val:.2f} MHz" if val is not None else "N/A"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--netlist", type=Path, required=True)
    parser.add_argument("--spef", type=Path, required=True)
    parser.add_argument("--sdc", type=Path, default=Path("src/constraint.sdc"))
    parser.add_argument("--pdk-root", type=Path, required=True)
    parser.add_argument("--top", default="tt_um_sandeep271958_uplse")
    parser.add_argument(
        "--derates",
        nargs="+",
        default=["1.00:1.00", "0.95:1.05", "0.90:1.10"],
        help="List of early:late derate pairs",
    )
    args = parser.parse_args()

    sta_bin = shutil.which("sta")
    is_openroad = False
    if sta_bin is None:
        sta_bin = shutil.which("openroad")
        is_openroad = True
    if sta_bin is None:
        print("ERROR: Neither `sta` nor `openroad` found in PATH", file=sys.stderr)
        return 1

    print(f"=== Read-Only OpenSTA Derate Audit ===")
    print(f"Tool:    {sta_bin} ({'openroad' if is_openroad else 'sta'})")
    print(f"Netlist: {args.netlist}")
    print(f"SPEF:    {args.spef}")
    print(f"SDC:     {args.sdc}")
    print(f"PDK:     {args.pdk_root}")

    rows = []
    for corner_name, corner_tag in CORNERS:
        libs = find_corner_libs(args.pdk_root, corner_tag)
        print(f"[libs {corner_name}] std={libs[0].name} io={libs[1].name} sram={libs[2].name}")
        for pair in args.derates:
            e_str, l_str = pair.split(":", 1)
            row = run_single(
                sta_bin=sta_bin,
                is_openroad=is_openroad,
                netlist=args.netlist,
                spef=args.spef,
                sdc=args.sdc,
                top=args.top,
                libs=libs,
                corner_name=corner_name,
                early=float(e_str),
                late=float(l_str),
            )
            rows.append(row)

    print("\n| Corner | Early / Late Derate | Full Setup WNS | Setup TNS | Core r2r Setup WNS | Core r2r Fmax | Full Hold WNS | Hold TNS | Core r2r Hold WNS |")
    print("| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |")
    for r in rows:
        print(
            f"| `{r['corner']}` | `{r['derate']}` | {fmt(r['wns_max'])} | {fmt(r['tns_max'])} | "
            f"{fmt(r['r2r_max'])} | {fmt_fmax(r['fmax_r2r'])} | {fmt(r['wns_min'])} | {fmt(r['tns_min'])} | {fmt(r['r2r_min'])} |"
        )

    # Check baseline agreement against Attempt #17 STAPostPNR (+1.3422 ns nom_slow setup, +0.2116 ns nom_fast hold)
    for r in rows:
        if r["derate"] == "1.00/1.00" and r["corner"] == "nom_slow_1p08V_125C" and r["wns_max"] is not None:
            print(f"\n[check] Baseline nom_slow setup WNS = {r['wns_max']:+.4f} ns (official STAPostPNR: +1.3422 ns, delta={r['wns_max']-1.3422:+.4f} ns)")
        if r["derate"] == "1.00/1.00" and r["corner"] == "nom_fast_1p32V_m40C" and r["wns_min"] is not None:
            print(f"[check] Baseline nom_fast hold  WNS = {r['wns_min']:+.4f} ns (official STAPostPNR: +0.2116 ns, delta={r['wns_min']-0.2116:+.4f} ns)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
