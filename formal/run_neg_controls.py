#!/usr/bin/env python3
"""
Automated 9-Planted-Bug Formal Negative-Control Runner (`T4.2`, Closing `F5`).

Mutates isolated temporary copies of `src/` + `formal/` (NEVER modifies `src/`
in place) and verifies:
  1. Every positive formal proof in `pe_fetch.sby` & `pe_formal.sby` PASSED.
  2. Every one of the 9 planted bugs FAILS its target SymbiYosys task with a
     genuine formal assertion failure (`Assert failed in ...`), NOT a Verilog
     syntax/parse/tooling error.

Usage:
  python3 formal/run_neg_controls.py                          # CI mode (after sby)
  python3 formal/run_neg_controls.py --run-positive           # Run positive SBY too
  python3 formal/run_neg_controls.py --lint-only --verilator ~/verilator/bin/verilator
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent

POSITIVE_SUITES = [
    (
        "pe_fetch.sby",
        ["fetch_prove", "fetch_cover"],
    ),
    (
        "pe_formal.sby",
        [
            "fifo_prove",
            "fifo_order_bmc",
            "fifo_cover",
            "crossbar_prove",
            "crossbar_cover",
            "host_spi_prove",
            "host_spi_cover",
            "prng_prove",
            "prng_cover",
            "assert_prove",
            "assert_cover",
            "trace_prove",
            "trace_cover",
            "plse_prove",
            "plse_cover",
            "core_prove",
            "core_cover",
            "top_bmc",
        ],
    ),
]


@dataclass(frozen=True)
class Mutant:
    nc_id: str
    module: str
    description: str
    rel_file: str
    target_snippet: str
    mutant_snippet: str
    sby_file: str
    sby_task: str
    lint_top: str
    lint_files: List[str]
    lint_defines: List[str]


MUTANTS: List[Mutant] = [
    Mutant(
        nc_id="NC-01",
        module="pe_fetch",
        description="skid credit off-by-one (`<` -> `<=`)",
        rel_file="src/pe_fetch.sv",
        target_snippet="wire launch_next = (credits_after_retire < 3'd2);",
        mutant_snippet="wire launch_next = (credits_after_retire <= 3'd2);",
        sby_file="pe_fetch.sby",
        sby_task="fetch_prove",
        lint_top="pe_fetch_tb",
        lint_files=["src/pe_host_spi.sv", "src/pe_fetch.sv", "formal/pe_fetch_tb.sv"],
        lint_defines=["-DFORMAL"],
    ),
    Mutant(
        nc_id="NC-02",
        module="pe_prng",
        description="all-zero lockup guard removed",
        rel_file="src/pe_prng.sv",
        target_snippet="lfsr_raw_q <= (seed_wdata == 32'd0) ? 32'd0 : (seed_wdata ^ PRNG_DEFAULT_SEED);",
        mutant_snippet="lfsr_raw_q <= (seed_wdata ^ PRNG_DEFAULT_SEED);",
        sby_file="pe_formal.sby",
        sby_task="prng_prove",
        lint_top="pe_prng",
        lint_files=["src/pe_prng.sv"],
        lint_defines=["-DFORMAL"],
    ),
    Mutant(
        nc_id="NC-03",
        module="pe_trace",
        description="SRAM mutex bypass (host write allowed while trace_busy)",
        rel_file="src/pe_trace.sv",
        target_snippet="                if (!trace_busy) begin\n                    if (trace_wr_en) begin",
        mutant_snippet="                if (1'b1) begin\n                    if (trace_wr_en) begin",
        sby_file="pe_formal.sby",
        sby_task="trace_prove",
        lint_top="pe_trace_tb",
        lint_files=["src/pe_trace.sv", "formal/pe_formal_tbs.sv"],
        lint_defines=["-DFORMAL"],
    ),
    Mutant(
        nc_id="NC-04",
        module="pe_host_spi",
        description="F4 runtime WRAP_* write interlock removed",
        rel_file="src/pe_host_spi.sv",
        target_snippet=(
            "                    REG_C0_WRAP_TARGET:  if (!core0_en) c0_wrap_target    <= reg_wr_data_16;\n"
            "                    REG_C0_WRAP_END:     if (!core0_en) c0_wrap_end_raw_q <= reg_wr_data_16 ^ DEF_WRAP_END;"
        ),
        mutant_snippet=(
            "                    REG_C0_WRAP_TARGET:  c0_wrap_target    <= reg_wr_data_16;\n"
            "                    REG_C0_WRAP_END:     c0_wrap_end_raw_q <= reg_wr_data_16 ^ DEF_WRAP_END;"
        ),
        sby_file="pe_formal.sby",
        sby_task="host_spi_prove",
        lint_top="pe_host_spi_tb",
        lint_files=["src/pe_host_spi.sv", "formal/pe_formal_tbs.sv"],
        lint_defines=["-DFORMAL"],
    ),
    Mutant(
        nc_id="NC-05",
        module="pe_plse",
        description="S1 crc_mismatch_q latches on non-frame-end cycle",
        rel_file="src/pe_plse.sv",
        target_snippet="        if (crc_dir && crc_en_reg && !next_crc_en) begin",
        mutant_snippet="        if (crc_dir && crc_en_reg) begin",
        sby_file="pe_formal.sby",
        sby_task="plse_prove",
        lint_top="pe_plse_tb",
        lint_files=["src/pe_plse.sv", "formal/assertions.sv", "formal/pe_formal_tbs.sv"],
        lint_defines=["-DFORMAL", "-DUNIT_PLSE_FORMAL"],
    ),
    Mutant(
        nc_id="NC-06",
        module="pe_core",
        description="S2 act_parity halt lets side-set through",
        rel_file="src/pe_core.sv",
        target_snippet=(
            "            end else if (act_parity) begin\n"
            "                // S2 fail-safe: stall BEFORE side-set and opcode execution on SRAM parity error\n"
            "                next_parity_err = 1'b1;\n"
            "                next_stalled    = 1'b1;"
        ),
        mutant_snippet=(
            "            end else if (act_parity) begin\n"
            "                // S2 fail-safe: stall BEFORE side-set and opcode execution on SRAM parity error\n"
            "                exec_apply_ss   = 1'b1;\n"
            "                next_parity_err = 1'b1;\n"
            "                next_stalled    = 1'b1;"
        ),
        sby_file="pe_formal.sby",
        sby_task="core_prove",
        lint_top="pe_core_tb",
        lint_files=[
            "src/pe_fifo.sv",
            "src/pe_shifter.sv",
            "src/pe_fetch.sv",
            "src/pe_core.sv",
            "formal/assertions.sv",
            "formal/pe_formal_tbs.sv",
        ],
        lint_defines=["-DFORMAL"],
    ),
    Mutant(
        nc_id="NC-07",
        module="pe_fifo",
        description="full flag asserted prematurely at count 3",
        rel_file="src/pe_fifo.sv",
        target_snippet="    assign full        = (count == DEPTH[2:0]);",
        mutant_snippet="    assign full        = (count >= (DEPTH[2:0] - 3'd1));",
        sby_file="pe_formal.sby",
        sby_task="fifo_prove",
        lint_top="pe_fifo_tb",
        lint_files=["src/pe_fifo.sv", "formal/assertions.sv", "formal/pe_formal_tbs.sv"],
        lint_defines=["-DFORMAL"],
    ),
    Mutant(
        nc_id="NC-08",
        module="pe_crossbar",
        description="BYPASS_PADS fails to force uio_oe = 0",
        rel_file="src/pe_crossbar.sv",
        target_snippet=(
            "        if (xbar_ctrl[3]) begin\n"
            "            next_uio_oe         = 8'h00;\n"
            "            next_uo_out_hi[7:2] = 6'd0;\n"
            "        end"
        ),
        mutant_snippet=(
            "        if (xbar_ctrl[3]) begin\n"
            "            next_uo_out_hi[7:2] = 6'd0;\n"
            "        end"
        ),
        sby_file="pe_formal.sby",
        sby_task="crossbar_prove",
        lint_top="pe_crossbar_tb",
        lint_files=["src/pe_crossbar.sv", "formal/assertions.sv", "formal/pe_formal_tbs.sv"],
        lint_defines=["-DFORMAL"],
    ),
    Mutant(
        nc_id="NC-09",
        module="pe_assert",
        description="W1C priority inverted on ASSERT_STATUS (clear beats fire)",
        rel_file="src/pe_assert.sv",
        target_snippet=(
            "            // New rule fire wins over W1C clear on the same bit\n"
            "            rule_fired_sticky_q <= sticky_after_w1c | rule_fire;"
        ),
        mutant_snippet=(
            "            // Mutated: W1C clear beats simultaneous new rule fire\n"
            "            rule_fired_sticky_q <= status_wr_en ? ((sticky_after_w1c | rule_fire) & ~status_wdata[1:0]) : (rule_fired_sticky_q | rule_fire);"
        ),
        sby_file="pe_formal.sby",
        sby_task="assert_prove",
        lint_top="pe_assert_tb",
        lint_files=["src/pe_assert.sv", "formal/pe_formal_tbs.sv"],
        lint_defines=["-DFORMAL"],
    ),
]


def _copy_workspace(dst: Path) -> None:
    shutil.copytree(REPO_ROOT / "src", dst / "src")
    formal_dst = dst / "formal"
    formal_dst.mkdir(parents=True, exist_ok=True)
    for entry in (REPO_ROOT / "formal").iterdir():
        if entry.is_file() and entry.suffix in {".sv", ".v", ".sby", ".py"}:
            shutil.copy2(entry, formal_dst / entry.name)


def _apply_mutant(work_dir: Path, mut: Mutant) -> None:
    target_path = work_dir / mut.rel_file
    if not target_path.exists():
        raise FileNotFoundError(f"[{mut.nc_id}] Missing target file: {mut.rel_file}")
    text = target_path.read_text(encoding="utf-8")
    count = text.count(mut.target_snippet)
    if count != 1:
        raise RuntimeError(
            f"[{mut.nc_id}] Expected exactly 1 match for mutation snippet in "
            f"{mut.rel_file}, found {count}."
        )
    mutated = text.replace(mut.target_snippet, mut.mutant_snippet, 1)
    target_path.write_text(mutated, encoding="utf-8")


def _extract_assert_detail(log_text: str) -> Optional[str]:
    for line in log_text.splitlines():
        if "Assert failed in" in line:
            # Trim verbose SBY timestamp prefix if present
            m = re.search(r"(Assert failed in .*)", line)
            return m.group(1).strip() if m else line.strip()
    return None


def _check_positive_suites(run_positive: bool) -> bool:
    if run_positive:
        for sby_file, _tasks in POSITIVE_SUITES:
            print(f"[POS] Running: sby -f formal/{sby_file}", flush=True)
            proc = subprocess.run(
                ["sby", "-f", f"formal/{sby_file}"],
                cwd=REPO_ROOT,
                text=True,
                capture_output=False,
            )
            if proc.returncode != 0:
                print(f"[POS] ERROR: sby -f formal/{sby_file} exited {proc.returncode}")
                return False

    all_ok = True
    for sby_file, tasks in POSITIVE_SUITES:
        stem = Path(sby_file).stem
        for task in tasks:
            status_path = REPO_ROOT / "formal" / f"{stem}_{task}" / "status"
            if not status_path.exists():
                print(f"[POS] MISSING status file: {status_path.relative_to(REPO_ROOT)}")
                all_ok = False
                continue
            status = status_path.read_text(encoding="utf-8").strip().split()[0]
            if status != "PASS":
                print(f"[POS] FAIL: {stem}_{task} status={status}")
                all_ok = False
            else:
                print(f"[POS] PASS: {stem}_{task}")
    return all_ok


def _run_lint_only(verilator_bin: str) -> int:
    print(f"=== Lint-checking {len(MUTANTS)} isolated planted-bug mutants with {verilator_bin} ===")
    failures = 0
    for mut in MUTANTS:
        with tempfile.TemporaryDirectory(prefix=f"uplse_{mut.nc_id}_") as tmp:
            work_dir = Path(tmp)
            _copy_workspace(work_dir)
            _apply_mutant(work_dir, mut)
            cmd = [
                verilator_bin,
                "--lint-only",
                "-Wall",
                "-Wno-DECLFILENAME",
                *mut.lint_defines,
                "--assert",
                "-Isrc",
                "--top-module",
                mut.lint_top,
                *mut.lint_files,
            ]
            t0 = time.monotonic()
            proc = subprocess.run(cmd, cwd=work_dir, text=True, capture_output=True)
            dt = time.monotonic() - t0
            if proc.returncode != 0:
                failures += 1
                print(f"[LINT FAIL] {mut.nc_id} ({mut.module}): rc={proc.returncode} ({dt:.2f}s)")
                if proc.stdout:
                    print(proc.stdout.strip())
                if proc.stderr:
                    print(proc.stderr.strip())
            else:
                print(f"[LINT OK]   {mut.nc_id} ({mut.module}) -> {mut.sby_file}:{mut.sby_task} ({dt:.2f}s)")

    if failures:
        print(f"ERROR: {failures}/{len(MUTANTS)} mutants failed Verilator lint.")
        return 1
    print(f"ALL {len(MUTANTS)}/{len(MUTANTS)} mutants matched uniquely and passed Verilator -Wall lint.")
    return 0


def _run_sby_mutants(timeout_s: int) -> int:
    rows = []
    caught = 0

    for mut in MUTANTS:
        t0 = time.monotonic()
        with tempfile.TemporaryDirectory(prefix=f"uplse_{mut.nc_id}_") as tmp:
            work_dir = Path(tmp)
            _copy_workspace(work_dir)
            _apply_mutant(work_dir, mut)

            cmd = ["sby", "-f", f"formal/{mut.sby_file}", mut.sby_task]
            try:
                proc = subprocess.run(
                    cmd,
                    cwd=work_dir,
                    text=True,
                    capture_output=True,
                    timeout=timeout_s,
                )
                stdout = (proc.stdout or "") + "\n" + (proc.stderr or "")
                rc = proc.returncode
                timed_out = False
            except subprocess.TimeoutExpired as exc:
                stdout = (exc.stdout or "") + "\n" + (exc.stderr or "")
                rc = -1
                timed_out = True

            dt = time.monotonic() - t0
            stem = Path(mut.sby_file).stem
            task_dir = work_dir / "formal" / f"{stem}_{mut.sby_task}"
            status_path = task_dir / "status"
            status = status_path.read_text(encoding="utf-8").strip().split()[0] if status_path.exists() else "NO_STATUS"

            log_blobs = [stdout]
            for log_name in (
                "logfile.txt",
                "engine_0/logfile.txt",
                "engine_0/logfile_basecase.txt",
                "engine_0/logfile_induct.txt",
            ):
                lp = task_dir / log_name
                if lp.exists():
                    log_blobs.append(lp.read_text(encoding="utf-8", errors="replace"))
            combined = "\n".join(log_blobs)
            assert_detail = _extract_assert_detail(combined)

            if timed_out:
                verdict = "TIMEOUT"
                detail = f"Exceeded {timeout_s}s"
            elif rc != 0 and status in {"FAIL", "UNKNOWN"} and assert_detail is not None:
                # In SBY `mode prove`, a basecase counterexample reports FAIL (rc=2) while an
                # induction counterexample reports UNKNOWN (rc=4) with `Assert failed in ...`
                # (expected for bugs behind >depth-cycle serial SPI setup like NC-01 & NC-04).
                verdict = "CAUGHT (basecase)" if status == "FAIL" else "CAUGHT (induction)"
                detail = assert_detail
                caught += 1
            elif status == "PASS":
                verdict = "ESCAPED"
                detail = "Mutant unexpectedly PASSED formal proof!"
            else:
                verdict = "TOOL_ERR"
                tail = " | ".join(line.strip() for line in stdout.strip().splitlines()[-3:])
                detail = f"rc={rc} status={status} ({tail})"

            rows.append((mut, verdict, dt, detail))
            print(f"[{verdict:18s}] {mut.nc_id} {mut.module:<12s} {mut.sby_file}:{mut.sby_task:<15s} ({dt:.2f}s) {detail}", flush=True)

    print("\n### Negative-Control Summary (9 Planted Bugs)\n")
    print("| ID | Module | Planted Defect | Target SBY Task | Expected | Actual | Time | Witness |")
    print("| :--- | :--- | :--- | :--- | :---: | :---: | ---: | :--- |")
    for mut, verdict, dt, detail in rows:
        safe_detail = detail.replace("|", "\\|")
        print(
            f"| `{mut.nc_id}` | `{mut.module}` | {mut.description} | "
            f"`{mut.sby_file}:{mut.sby_task}` | FAIL | **{verdict}** | {dt:.2f}s | `{safe_detail}` |"
        )
    print(f"\nCaught: {caught}/{len(MUTANTS)}")
    return 0 if caught == len(MUTANTS) else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Run 9 planted-bug formal negative controls.")
    parser.add_argument("--lint-only", action="store_true", help="Validate mutant syntax with Verilator only.")
    parser.add_argument("--verilator", default="verilator", help="Path to verilator binary for --lint-only.")
    parser.add_argument("--run-positive", action="store_true", help="Run positive SBY suites before mutants.")
    parser.add_argument("--timeout", type=int, default=180, help="Per-mutant SBY timeout in seconds.")
    args = parser.parse_args()

    if args.lint_only:
        return _run_lint_only(args.verilator)

    if not _check_positive_suites(args.run_positive):
        print("ERROR: Positive formal suite check failed; aborting negative controls.")
        return 1

    return _run_sby_mutants(args.timeout)


if __name__ == "__main__":
    sys.exit(main())
